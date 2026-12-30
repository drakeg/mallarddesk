"""Reads one email: who wrote it, what is new in it, and which files came along. Nothing here touches the database."""
import hashlib
import re
from dataclasses import dataclass, field
from email import message_from_bytes, policy
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser

MARKER="--- Write your reply above this line ---"
# Where the part that was written before begins, in the words of common mail programs.
OLDER=re.compile(r"^[>\s]*(-{2,}\s*(original message|forwarded message|ursprüngliche nachricht|message d'origine|mensaje original).*|_{10,}|\*?(from|sent|to|cc|subject|date|von|gesendet|an|betreff|de|envoyé|enviado|para|asunto|objet)\*?\s*:.*)$",re.I)
ADDRESS=re.compile(r"[^@\s<>\"',;:]+@[^@\s<>\"',;:]+\.[^@\s<>\"',;:]+")
IDS=re.compile(r"<[^<>\s]{3,240}>")

@dataclass
class Letter:
    id: str
    refs: list
    name: str
    sender: str
    recipients: set
    subject: str
    text: str
    files: list = field(default_factory=list)
    automatic: bool = False
    bounce: bool = False

def clean(text):
    """PostgreSQL refuses NUL, and half a character can't be stored."""
    return "".join(" " if c.isspace() and c not in "\n\t" else c for c in str(text).encode("utf-8","replace").decode("utf-8").replace("\r\n","\n").replace("\r","\n") if c.isspace() or c.isprintable() or c in "\u200d\u00ad")

def line(text): return " ".join(clean(text).split())

class Words(HTMLParser):
    """The words of an HTML message, with line breaks where a reader sees them."""
    BREAKS={"br","p","div","tr","li","h1","h2","h3","h4","table","blockquote","hr"}
    HIDDEN={"script","style","head","title"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out,self.hidden=[],0
    def handle_starttag(self,tag,attrs):
        if tag in self.HIDDEN: self.hidden+=1
        elif tag in self.BREAKS: self.out.append("\n")
        if tag=="li": self.out.append("- ")
    def handle_endtag(self,tag):
        if tag in self.HIDDEN: self.hidden=max(0,self.hidden-1)
        elif tag in ("p","div","tr","h1","h2","h3","h4","table","blockquote"): self.out.append("\n")
    def handle_data(self,data):
        if not self.hidden: self.out.append(re.sub(r"\s+"," ",data))

def from_html(html):
    reader=Words()
    reader.feed(html)
    reader.close()
    rows=[" ".join(row.split()) for row in "".join(reader.out).split("\n")]
    return re.sub(r"\n{3,}","\n\n","\n".join(rows)).strip()

def words(part):
    try: return part.get_content()
    except (LookupError,ValueError,KeyError,AttributeError):
        # An unknown or wrong character set still gives most of the text.
        return (part.get_payload(decode=True) or b"").decode("utf-8","replace")

def newest(text):
    """Only what was written now: the conversation already has the rest."""
    rows=text.split("\n")
    at=next((i for i,row in enumerate(rows) if MARKER.strip("- ") in row),None)
    if at is None: at=next((i for i,row in enumerate(rows) if re.match(r"^[>\s]*-{2,}\s*original message",row,re.I)),None)
    if at is None and not any(row.startswith(">") for row in rows): return text.strip()
    kept=rows if at is None else rows[:at]
    while kept:
        last=kept[-1].strip()
        if not last or last.startswith(">") or (at is not None and OLDER.match(last)): kept.pop()
        else: break
    # "On Monday 4 January 2027 at 10:15, Support <…> wrote:", which programs break over several lines.
    if kept and len(kept)<len(rows) and kept[-1].strip().endswith(":"):
        for size in range(1,min(4,len(kept)+1)):
            block=" ".join(kept[-size:])
            if (ADDRESS.search(block) or re.search(r"\b\d{1,2}[:.]\d\d\b",block)) and re.search(r"\d",block) and (size==len(kept) or not kept[-size-1].strip() or re.match(r"\s*(on|am|le|el|il|op|em)\b",kept[-size],re.I)):
                kept=kept[:-size]
                break
    found="\n".join(kept).strip()
    if found: return found
    # Written below the older part instead.
    return "\n".join(row for row in rows if not row.lstrip().startswith(">") and MARKER.strip("- ") not in row).strip()

def name_of(part,number):
    try: name=line(part.get_filename() or "")
    except (LookupError,ValueError): name=""
    if name: return name
    return f"message-{number}.eml" if part.get_content_type()=="message/rfc822" else f"file-{number}"

def attached(part):
    if part.get_content_type()=="message/rfc822":
        inner=part.get_payload()
        return inner[0].as_bytes() if isinstance(inner,list) and inner else b""
    return part.get_payload(decode=True) or b""

def read(raw,whole=True):
    """whole is False when only the first part of a very large message was fetched, so its files are incomplete."""
    message=message_from_bytes(raw,policy=policy.default)
    def header(name):
        try: return line(message.get(name) or "")
        except (LookupError,ValueError,IndexError,AttributeError,TypeError): return ""
    def people(*names):
        rows=[]
        for name in names:
            try: rows+=[clean(v) for v in message.get_all(name,[])]
            except (LookupError,ValueError,IndexError,AttributeError,TypeError): pass
        return [(line(n),a.strip()) for n,a in getaddresses(rows) if ADDRESS.fullmatch(a.strip())]
    name,sender=next(iter(people("From")),("",""))
    if re.match(r"(no|do)[-_.]?(not)?[-_.]?reply",sender,re.I): name,sender=next(iter(people("Reply-To")),(name,sender))
    returned=header("Return-Path")
    system=sender.split("@")[0].lower() in ("mailer-daemon","postmaster")
    report=message.get_content_type()=="multipart/report"
    automatic=system or report or returned=="<>" or header("Auto-Submitted").lower() not in ("","no") or header("Precedence").lower() in ("bulk","junk","list","auto_reply") or any(message.get(h) for h in ("List-Id","List-Unsubscribe","X-Autoreply","X-Autorespond"))
    text,files,number="",[],0
    body=None
    for wanted in ("plain","html"):
        try: found=message.get_body((wanted,))
        except (LookupError,ValueError,KeyError,AttributeError): found=None
        if found is None: continue
        body=found
        text=words(found)
        if wanted=="html": text=from_html(text)
        # Some programs send an empty text next to the real one in HTML.
        if text.strip(): break
    def walk(part):
        """Every part but the insides of attached messages."""
        if part.is_multipart() and part.get_content_type()!="message/rfc822":
            for inner in part.iter_parts(): yield from walk(inner)
        else: yield part
    for part in walk(message):
        if part is body or part.is_multipart() and part.get_content_type()!="message/rfc822": continue
        kind=part.get_content_type()
        if part.get_content_disposition()!="attachment" and (kind in ("text/plain","text/html") and not part.get_filename() or kind.startswith("multipart/")): continue
        number+=1
        data=attached(part)
        # Logos and tracking dots in signatures.
        if not data or (part.get_content_disposition()!="attachment" and part.get("Content-ID") and len(data)<10_000): continue
        files.append((name_of(part,number),data))
    own=IDS.search(header("Message-ID"))
    return Letter(id=own[0] if own else f"<{hashlib.sha256(raw).hexdigest()}@no-id>",refs=IDS.findall(header("In-Reply-To"))+IDS.findall(header("References"))[::-1],
        name=name[:120],sender=sender if len(sender)<=254 else "",recipients={a.casefold() for _,a in people("To","Cc","Delivered-To","X-Original-To","Envelope-To")},
        subject=header("Subject"),text=clean(text).strip(),files=files if whole else [],automatic=bool(automatic),bounce=system or report)
