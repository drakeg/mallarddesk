"""Markdown for pages and task descriptions. Raw HTML is always shown as text."""
import re
from dataclasses import dataclass, field
from urllib.parse import urlencode
from django.db.models import F, Q
from django.urls import reverse
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe
from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token
from mdit_py_plugins.tasklists import tasklists_plugin
from .models import KnowledgePage, KnowledgeRevision, Task

TASK=re.compile(r"(?<![\w#/&-])(#[1-9]\d{0,17}|[A-Z][A-Z0-9]{1,9}-[1-9]\d{0,17})(?![\w-])")
FILE=re.compile(r"/projects/\d+/knowledge/files/(\d{1,18})/$")
PAGE_LIMIT=200

def page_rule(state,silent):
    """[[Page title]] links to a page in the same project."""
    if state.linkLevel or not state.src.startswith("[[",state.pos): return False
    end=state.src.find("]]",state.pos+2,state.pos+PAGE_LIMIT+4)
    title=state.src[state.pos+2:end].strip() if end>0 else ""
    if not title or "\n" in title or "[" in title: return False
    if not silent: state.push("page_ref","",0).content=title
    state.pos=end+2
    return True

def task_rule(state):
    """#12 links to a task in the same project and MD-12 to one in the workspace, except in code and in links."""
    for block in state.tokens:
        if block.type!="inline": continue
        found,inside=[],0
        for token in block.children:
            inside+=(token.type=="link_open")-(token.type=="link_close")
            if token.type!="text" or inside or not TASK.search(token.content):
                found.append(token)
                continue
            for i,part in enumerate(TASK.split(token.content)):
                if part: found.append(Token("task_ref" if i%2 else "text","",0,content=part))
        block.children=found

def render_page(self,tokens,index,options,env):
    title=tokens[index].content
    refs=env["refs"]
    page=refs.pages.get(title.lower())
    if page and refs.public: return format_html('<a href="{}">{}</a>',reverse("help_article",args=[refs.public,page]),title)
    if page: return format_html('<a href="{}">{}</a>',reverse("knowledge_page",args=[refs.project.pk,page]),title)
    if refs.write: return format_html('<a class="missing" href="{}?{}" title="Create this page">{}</a>',reverse("knowledge_new",args=[refs.project.pk]),urlencode({"title":title}),title)
    return escape(title)

def render_task(self,tokens,index,options,env):
    name=tokens[index].content
    task=env["refs"].tasks.get(name)
    return name if not task else format_html('<a href="{}" title="{}">{}</a>',reverse("edit",args=[task.project_id,task.pk]),task.title,name)

def public_file(token,name,env):
    """In the help center, a page's files come from an address that needs no account."""
    found=FILE.match(token.attrGet(name) or "")
    if found and env["refs"].public: token.attrSet(name,reverse("help_file",args=[env["refs"].public,found[1]]))

def render_image(self,tokens,index,options,env):
    public_file(tokens[index],"src",env)
    return RendererHTML.image(self,tokens,index,options,env)

def render_link(self,tokens,index,options,env):
    public_file(tokens[index],"href",env)
    if not tokens[index].attrGet("href").startswith(("/","#")): tokens[index].attrSet("rel","nofollow noopener")
    return self.renderToken(tokens,index,options,env)

def build():
    md=MarkdownIt("commonmark",{"html":False,"linkify":True,"breaks":True}).enable(["table","strikethrough","linkify"]).use(tasklists_plugin)
    # Bare words such as notes.md or manage.py must not become web addresses.
    md.linkify.set({"fuzzy_link":False,"fuzzy_email":False})
    md.inline.ruler.before("link","page_ref",page_rule)
    md.core.ruler.push("task_ref",task_rule)
    md.add_render_rule("page_ref",render_page)
    md.add_render_rule("task_ref",render_task)
    md.add_render_rule("link_open",render_link)
    md.add_render_rule("image",render_image)
    # A wide table scrolls by itself, also from the keyboard.
    md.add_render_rule("table_open",lambda self,*a:'<div class="scroll" tabindex="0" role="region" aria-label="Table"><table>')
    md.add_render_rule("table_close",lambda self,*a:"</table></div>")
    md.add_render_rule("fence",render_fence)
    return md
def render_fence(self,tokens,index,options,env):
    html=RendererHTML.fence(self,tokens,index,options,env)
    # The browser draws it. Without scripts, the text of the diagram stays readable.
    return f'<div class="diagram">{html}</div>' if tokens[index].info.strip().lower()=="mermaid" else html
MD=build()

@dataclass
class Refs:
    project: object
    write: bool=False
    # The help desk's public code, when a customer reads it.
    public: str=""
    pages: dict=field(default_factory=dict)
    tasks: dict=field(default_factory=dict)

def named(tokens):
    """The page titles and task numbers that parsed text refers to."""
    titles,numbers=set(),set()
    for block in tokens:
        for token in block.children or ():
            if token.type=="page_ref": titles.add(token.content.lower())
            elif token.type=="task_ref": numbers.add(token.content)
    return titles,numbers

def find_pages(project,titles):
    """Lowercase title to page number. A renamed page is still found by a title it once had."""
    if not titles: return {}
    found={}
    for pk,title in project.pages.order_by(F("archived").desc(nulls_last=True),"-pk").values_list("pk","title"):
        # Written last, so it wins: a page in use before an archived one, then the oldest.
        if title.lower() in titles: found[title.lower()]=pk
    missing=titles-found.keys()
    if missing:
        match=Q()
        for title in missing: match|=Q(title__iexact=title)
        for pk,title in KnowledgeRevision.objects.filter(match,page__project=project).order_by("pk").values_list("page_id","title"): found.setdefault(title.lower(),pk)
    return found

def find_tasks(project,names):
    """The tasks that names such as #12 and MD-12 stand for."""
    match=Q()
    for name in names:
        if name[0]=="#": match|=Q(project=project,number=name[1:])
        else:
            key,_,number=name.rpartition("-")
            match|=Q(project__space=project.space_id,project__key=key,number=number)
    found={}
    if match:
        for task in Task.objects.filter(match).select_related("project"):
            found[task.label]=task
            if task.project_id==project.pk: found[f"#{task.number}"]=task
    return found

def render(text,project,write=False,title=None,public=""):
    tokens=MD.parse(text)
    # Many documents repeat their title as the first heading.
    if title and len(tokens)>2 and tokens[0].type=="heading_open" and tokens[0].tag=="h1" and tokens[1].content.strip().lower()==title.strip().lower(): tokens=tokens[3:]
    for token in tokens:
        # The page already has an h1 and an h2.
        if token.type in ("heading_open","heading_close"): token.tag=f"h{min(int(token.tag[1])+2,6)}"
    titles,numbers=named(tokens)
    refs=Refs(project,write,public,find_pages(project,titles),{} if public else find_tasks(project,numbers))
    if public:
        shown=set(project.pages.filter(public=True,archived__isnull=True).values_list("pk",flat=True))
        refs.pages={name:pk for name,pk in refs.pages.items() if pk in shown}
    return mark_safe(MD.renderer.render(tokens,MD.options,{"refs":refs}))

def pages_naming_task(task):
    """Pages in use that mention #12 in this project, or MD-12 in the workspace."""
    pages=KnowledgePage.objects.filter(Q(project=task.project_id,body__contains=f"#{task.number}")|Q(project__space=task.project.space_id,body__contains=task.label),archived__isnull=True)
    names=lambda p:{task.label,f"#{task.number}"} if p.project_id==task.project_id else {task.label}
    return [p for p in pages.order_by("title","pk") if names(p)&named(MD.parse(p.body))[1]]

def pages_naming_page(page):
    """Pages in use that link here with [[title]], by this title or an earlier one."""
    titles={t.lower() for t in page.revisions.values_list("title",flat=True)}|{page.title.lower()}
    match=Q()
    for title in titles: match|=Q(body__icontains=title)
    found=[]
    for other in page.project.pages.filter(match,archived__isnull=True,body__contains="[[").exclude(pk=page.pk).order_by("title","pk"):
        wanted=named(MD.parse(other.body))[0]&titles
        if wanted and page.pk in find_pages(page.project,wanted).values(): found.append(other)
    return found
