"""The API's description: one source for the page that people read and the OpenAPI file that programs read."""
import json
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_safe
from .models import Task

def text(about,**more): return {"type":"string","description":about,**more}
def number(about,**more): return {"type":"integer","description":about,**more}
def flag(about): return {"type":"boolean","description":about}
def maybe(schema): return {**schema,"type":[schema["type"],"null"]}
def many(items,about=""): return {"type":"array","items":items,**({"description":about} if about else {})}
def group(properties,about=""): return {"type":"object","properties":properties,**({"description":about} if about else {})}
def ref(name): return {"$ref":f"#/components/schemas/{name}"}
MOMENT={"format":"date-time"}
DAY={"format":"date"}
STATUS=[k for k,_ in Task.STATES]
TYPES=[k for k,_ in Task.TYPES]
PRIORITY=["low","normal","high"]
COUNT=lambda about:group({"items":number("Stories, tasks and bugs."),"points":number("Their points.")},about)

SCHEMAS={
    "Project":group({"id":text("The project's ID."),"name":text("Its name."),"key":text("The letters in front of its numbers, such as MD."),"kind":text("Project management or help desk.",enum=["work","desk"]),"pages":number("How many documentation pages it has."),
        "fields":many(group({"name":text("Its name."),"type":text("What it holds.",enum=["text","number","date","choice","check"]),"options":many({"type":"string"},"What a choice field offers.")}),"The project's own fields."),"tasks":group({s:number(f"Tasks that count as {s}.") for s in STATUS},"Tasks by status.")}),
    "Task":group({"id":text("The task's ID."),"project_id":text("Its project."),"key":text("Its number as people see it, such as MD-12."),"title":text("One line."),"description":text("Markdown."),"status":text("One of four, whatever the project calls its columns.",enum=STATUS),"column":text("The name of its board column."),
        "priority":text("How urgent it is.",enum=PRIORITY),"type":text("request in a help desk.",enum=TYPES),"points":maybe(number("Story points.")),"parent_id":maybe(text("Its epic, or what a subtask is part of.")),"sprint_id":maybe(text("Its sprint. null is the backlog.")),
        "assignee_id":maybe(text("Who works on it.")),"due":maybe(text("The day it is due.",**DAY)),"position":number("Its place in the project's one order, which the backlog, sprints and the board share. Smaller comes first."),"fields":{"type":"object","description":"The project's own fields by name.","additionalProperties":True},"updated_at":text("When it last changed.",**MOMENT),
        "references":many(group({"provider":text("Which app."),"external_id":text("Its own number for this."),"url":text("Where it is, or empty.")}),"Records in other apps.")}),
    "Member":group({"id":text("The person's ID."),"username":text("Their user name, as in @pat."),"name":text("Their name, or empty."),"role":text("What they may do.",enum=["owner","admin","member","viewer"])}),
    "Comment":group({"id":text("The comment's ID."),"task_id":text("Its task."),"body":text("Markdown."),"author":maybe(text("A person's user name.")),"app":maybe(text("The app that wrote it.")),"external_id":maybe(text("That app's own ID for it.")),"public":flag("On a request: whether the customer sees it."),"from_customer":flag("Whether the customer wrote it."),"created_at":text("When it was written.",**MOMENT),
        "files":many(group({"id":text("The file's ID."),"name":text("Its name."),"size":number("Bytes.")}),"Files that came with it.")}),
    "Sprint":group({"id":text("The sprint's ID."),"project_id":text("Its project."),"name":text("Its name."),"goal":text("What it is for."),"starts":text("First day.",**DAY),"ends":text("Last day.",**DAY),"state":text("Where it is in its life.",enum=["planned","active","closed"]),"started_at":maybe(text("When it was started.",**MOMENT)),"completed_at":maybe(text("When it was completed.",**MOMENT)),
        "planned":maybe(COUNT("What was in it when it started.")),"total":COUNT("What is in it now, or was when it was completed."),"done":COUNT("How much of that is finished.")}),
    "Page":group({"id":text("The page's ID."),"project_id":text("Its project."),"title":text("Its title."),"body":text("Markdown."),"version":number("Goes up with every change to the title or body."),"updated_at":text("When it last changed.",**MOMENT),"parent_id":maybe(text("The page it is under.")),"task_ids":many({"type":"string"},"Linked tasks."),"archived":flag("Whether it is archived.")}),
    "Webhook":maybe(group({"url":text("Where messages go."),"active":flag("false after three days without an answer."),"delivered_at":maybe(text("The last message that arrived.",**MOMENT)),"waiting":number("Messages still to be sent."),"problem":maybe(text("What went wrong last."))})),
    "Error":group({"error":text("What is wrong, in words.")}),
}

TASK_BODY={"title":text("Up to 200 characters."),"description":text("Markdown, up to 100,000 characters."),"status":text("Moves it to the first column that counts as this.",enum=STATUS),"priority":text("normal unless you say otherwise.",enum=PRIORITY),"type":text("Not in a help desk.",enum=TYPES[:-1]),"points":maybe(number("0 to 999. Not in a help desk.",minimum=0,maximum=999)),
    "parent_id":maybe(text("An epic, or for a subtask a story, task or bug, in the same project.")),"sprint_id":maybe(text("A sprint of the same project that isn't completed. null is the backlog. Epics have none, and subtasks go with their parent.")),"assignee_id":maybe(text("A member of the workspace, who is notified. null is nobody.")),"due":maybe(text("Such as 2027-01-15. null is no date.",**DAY)),"before_id":text("Puts it in front of this task of the same project."),"after_id":text("Puts it behind this task. Send one of the two at most."),"fields":{"type":"object","description":"The project's own fields by name. null clears one, and those you leave out stay.","additionalProperties":True}}
REFERENCE=group({"provider":text("Which app.",enum=["paperclip","tickets","github"]),"external_id":text("Up to 160 characters."),"url":text("https:// or empty.")},"Ties the task to a record of yours. Sending it again returns the task that is already there.")
SPRINT_BODY={"name":text("Up to 120 characters."),"goal":text("Up to 5,000 characters."),"starts":text("Such as 2027-01-04.",**DAY),"ends":text("Not before starts.",**DAY)}
PAGE_BODY={"title":text("Up to 200 characters."),"body":text("Markdown."),"parent_id":maybe(text("Another page of the project, or null for the top.")),"task_ids":many({"type":"string"},"Replaces all linked tasks. Up to 100.")}
AFTER=("after",text("next_after of the page before."))

S_TASK={"id":"128","project_id":"4","key":"MD-12","title":"Show the sites on a map","description":"","status":"doing","column":"In progress","priority":"normal","type":"story","points":3,"parent_id":None,"sprint_id":"7","assignee_id":"2","due":"2027-01-15","position":5,"fields":{"Rig":"Trailer"},"updated_at":"2027-01-05T14:03:11.204518+00:00","references":[]}
S_SPRINT={"id":"7","project_id":"4","name":"January","goal":"Guests can find their site","starts":"2027-01-04","ends":"2027-01-15","state":"active","started_at":"2027-01-04T14:00:02.118204+00:00","completed_at":None,"planned":{"items":6,"points":18},"total":{"items":7,"points":20},"done":{"items":2,"points":5}}
S_COMMENT={"id":"51","task_id":"128","body":"The map loads now.","author":None,"app":"Build helper","external_id":"run-88","public":False,"from_customer":False,"created_at":"2027-01-05T15:20:40.551020+00:00","files":[]}
S_PAGE={"id":"9","project_id":"4","title":"Release steps","body":"1. Run the tests","version":2,"updated_at":"2027-01-05T15:31:08.330911+00:00","parent_id":None,"task_ids":["128"],"archived":False}
S_PROJECT={"id":"4","name":"Campground App","key":"CA","kind":"work","pages":3,"fields":[{"name":"Rig","type":"choice","options":["Van","Trailer"]}],"tasks":{"backlog":8,"todo":3,"doing":2,"done":21}}
S_MEMBER={"id":"2","username":"pat","name":"Pat Rowe","role":"member"}
S_HOOK={"url":"https://example.com/changes","active":True,"delivered_at":"2027-01-05T15:31:09.020114+00:00","waiting":0,"problem":None}

def one(item): return {"version":"1","item":item}
def page_of(item,**more): return {"version":"1",**more,"items":[item],"next_after":None}

def call(method,path,name,scope,returns,answer,about="",query=(),body=None,needs=(),sends=None,made=False,errors=()):
    """One call. returns is the schema of its item, or a list with that schema in it for a list."""
    return {"method":method,"path":path,"name":name,"scope":scope,"about":about,"query":query,"body":body,"needs":needs,"sends":sends,"returns":returns,"answer":answer,"made":made,"errors":errors}

GROUPS=[
    ("Projects","",[
        call("GET","/projects/","List projects","tasks:read",["Project"],page_of(S_PROJECT,space={"id":"1","name":"Mad Mallard"}),"Up to 100 at a time, in ID order. Archived projects are left out.",query=[AFTER]),
        call("POST","/projects/","Create a project","projects:write","Project",{**one(S_PROJECT),"replayed":False},"A name that already exists returns that project, with replayed set to true.",body={"name":text("Up to 120 characters.")},needs=["name"],sends={"name":"Campground App"},made=True,errors=(403,)),
    ]),
    ("People","",[
        call("GET","/members/","List the people of the workspace","tasks:read",["Member"],page_of(S_MEMBER),"Everyone who can be assigned work, up to 100 at a time. Email addresses are not included.",query=[AFTER]),
    ]),
    ("Tasks and requests","A task in a help desk project is a request from a customer. Both use the same calls.",[
        call("GET","/tasks/","List tasks","tasks:read",["Task"],page_of(S_TASK),"In ID order, or in backlog order with order=backlog and a project_id. Filters can be combined.",query=[("project_id",text("Only this project.")),("status",text("Only this status.",enum=STATUS)),("sprint_id",text("Only this sprint, or none for work without a sprint.")),("assignee_id",text("Only this person's, or none for work without an assignee.")),("order",text("The order people see. Needs project_id.",enum=["backlog"])),("updated_since",text("Changed at or after this moment, with an offset.",**MOMENT)),("provider",text("Only tasks tied to this app.")),("external_id",text("Together with provider: that app's own ID.")),("limit",number("1 to 100.",minimum=1,maximum=100)),AFTER]),
        call("POST","/tasks/","Create a task","tasks:write","Task",one(S_TASK),body={"project_id":text("Where it goes."),**TASK_BODY,"reference":REFERENCE},needs=["project_id","title"],sends={"project_id":"4","title":"Show the sites on a map","type":"story","points":3,"sprint_id":"7","due":"2027-01-15"},made=True,errors=(403,404)),
        call("GET","/tasks/{task_id}/","Read a task","tasks:read","Task",one(S_TASK),errors=(404,)),
        call("PATCH","/tasks/{task_id}/","Change a task","tasks:write","Task",one(S_TASK),"Send only what changes. To avoid overwriting someone else's change, send the updated_at you last saw in the If-Unmodified-Since-Version header; a task that changed since then returns 409. A new place in the order alone doesn't change updated_at.",body=TASK_BODY,sends={"status":"doing","sprint_id":"7","due":"2027-01-15"},errors=(404,409)),
        call("PUT","/tasks/{task_id}/references/{provider}/","Tie a task to a record of yours","tasks:write","Task",one({**S_TASK,"references":[{"provider":"github","external_id":"88","url":"https://example.com/issues/88"}]}),"Replaces the one it had for that app. The app is paperclip, tickets or github. A record that another task already has returns 409.",body={"external_id":REFERENCE["properties"]["external_id"],"url":REFERENCE["properties"]["url"]},needs=["external_id","url"],sends={"external_id":"88","url":"https://example.com/issues/88"},errors=(404,409)),
        call("DELETE","/tasks/{task_id}/references/{provider}/","Untie it","tasks:write","Task",one(S_TASK),errors=(404,)),
    ]),
    ("Comments","",[
        call("GET","/tasks/{task_id}/comments/","List comments","tasks:read",["Comment"],page_of(S_COMMENT),"The conversation, oldest first, up to 100 at a time.",query=[AFTER],errors=(404,)),
        call("POST","/tasks/{task_id}/comments/","Add a comment","tasks:write","Comment",one(S_COMMENT),"People it names with @, the assignee and others in the conversation are notified.",body={"body":text("Markdown, up to 20,000 characters."),"external_id":text("Your own ID for it. Sending it again returns the first comment, with replayed set to true."),"public":flag("On a request, true sends it to the customer, by email too if the help desk has that. Otherwise it is a note for the team.")},needs=["body"],sends={"body":"The map loads now.","external_id":"run-88"},made=True,errors=(403,404)),
    ]),
    ("Sprints","Put tasks in a sprint with sprint_id on the task. Help desks have no sprints.",[
        call("GET","/projects/{project_id}/sprints/","List sprints","tasks:read",["Sprint"],page_of(S_SPRINT),"Up to 50 at a time, in ID order.",query=[("state",text("Only these.",enum=["planned","active","closed"])),AFTER],errors=(404,)),
        call("POST","/projects/{project_id}/sprints/","Plan a sprint","tasks:write","Sprint",{**one({**S_SPRINT,"state":"planned","started_at":None,"planned":None}),"replayed":False},"The same name and dates again return the sprint that is already there, with replayed set to true.",body=SPRINT_BODY,needs=["name","starts","ends"],sends={"name":"January","goal":"Guests can find their site","starts":"2027-01-04","ends":"2027-01-15"},made=True,errors=(403,404)),
        call("GET","/projects/{project_id}/sprints/{sprint_id}/","Read a sprint","tasks:read","Sprint",one(S_SPRINT),errors=(404,)),
        call("PATCH","/projects/{project_id}/sprints/{sprint_id}/","Change, start or complete a sprint","tasks:write","Sprint",one(S_SPRINT),"Set state to active to start it, and to closed to complete it. One sprint runs at a time. Completing it moves unfinished work to next_sprint_id, or to the backlog. A completed sprint can't be changed.",body={**SPRINT_BODY,"state":text("planned, then active, then closed.",enum=["planned","active","closed"]),"next_sprint_id":maybe(text("With closed: the planned sprint that takes unfinished work."))},sends={"state":"closed","next_sprint_id":"8"},errors=(403,404,409)),
    ]),
    ("Documentation","",[
        call("GET","/projects/{project_id}/pages/","List pages","knowledge:read",["Page"],{"items":[S_PAGE],"next_after":None},"Up to 50 at a time, in ID order. Archived pages are left out.",query=[AFTER],errors=(404,)),
        call("POST","/projects/{project_id}/pages/","Write a page","knowledge:write","Page",{"item":S_PAGE},"In the text, #12 links to task 12 and [[Page title]] to a page.",body=PAGE_BODY,needs=["title"],sends={"title":"Release steps","body":"1. Run the tests"},made=True,errors=(403,404)),
        call("GET","/projects/{project_id}/pages/{page_id}/","Read a page","knowledge:read","Page",{"item":S_PAGE},errors=(404,)),
        call("PATCH","/projects/{project_id}/pages/{page_id}/","Change a page","knowledge:write","Page",{"item":S_PAGE},"Every earlier version is kept. If someone else changed the page after the version you send, you get 409.",body={"version":number("The version you read."),**PAGE_BODY},needs=["version"],sends={"version":1,"body":"1. Run the tests"},errors=(403,404,409)),
    ]),
    ("Webhook","Be told at once when something changes, instead of asking again and again. Each connection has one.",[
        call("GET","/webhook/","See how it is doing","tasks:read","Webhook",one(S_HOOK),"item is null while there is none."),
        call("PUT","/webhook/","Set it up","tasks:read","Webhook",one(S_HOOK),"Your address first gets a ping and has to answer with 2xx within three seconds. If it doesn't, you get 422 with the reason, and nothing changes.",body={"url":text("https:// and on the public internet."),"secret":text("32 to 200 characters that you make up. Every message is signed with it.",minLength=32,maxLength=200)},needs=["url","secret"],sends={"url":"https://example.com/changes","secret":"at-least-32-characters-you-made-up"},errors=(422,)),
        call("DELETE","/webhook/","End it","tasks:read","Webhook",one(None)),
    ]),
    ("Connection","",[
        call("POST","/connect/token/","Exchange a code for a token",None,None,{"version":"1","token":"ws_…","space":{"id":"1","name":"Mad Mallard"}},"For apps with a Connect button. After an owner approves at /connect/, the app's server sends the code within five minutes. A code works once.",body={"code":text("From the address the person came back to."),"verifier":text("Its SHA-256 was the challenge."),"return_to":text("The same address as before.")},needs=["code","verifier","return_to"],sends={"code":"…","verifier":"…","return_to":"https://example.com/connected"},made=True),
        call("DELETE","/connect/token/","Disconnect","tasks:read",None,{"version":"1","disconnected":True},"Ends the token that you send."),
    ]),
]
SCOPES={"tasks:read":"Read projects, people, tasks, comments and sprints","tasks:write":"Create and change tasks, comments and sprints","projects:write":"Create projects","knowledge:read":"Read documentation","knowledge:write":"Write documentation"}
PLACES={"project_id":"The project's ID.","task_id":"The task's ID.","sprint_id":"The sprint's ID.","page_id":"The page's ID.","provider":"paperclip, tickets or github."}
ERRORS={400:"Something in what you sent is wrong. Nothing was changed.",401:"The token is missing, ended or may not do this.",403:"The project or page is archived.",404:"There is no such thing in this workspace.",409:"It changed meanwhile, or that isn't possible right now.",413:"More than 256 KB.",422:"The address didn't answer as it should.",429:"More than 120 calls in a minute. Wait for the seconds in Retry-After."}

def places(path): return [part[1:-1] for part in path.split("/") if part.startswith("{")]

def openapi(base):
    paths={}
    for title,_,calls in GROUPS:
        for c in calls:
            made=c["returns"]
            item={"type":"array","items":ref(made[0])} if isinstance(made,list) else ref(made) if made else None
            shape=group({"items":item,"next_after":maybe(text("Send it as after for the next ones."))}) if isinstance(made,list) else group({"item":item}) if made else {"type":"object"}
            if made and "version" in c["answer"]: shape["properties"]={"version":{"type":"string"},**shape["properties"]}
            good={"description":"Done","content":{"application/json":{"schema":shape,"example":c["answer"]}}}
            answers={"200":good}
            if c["made"]: answers={"201":{**good,"description":"Created"},**({"200":{**good,"description":"It was already there"}} if made else {})}
            codes=[*([400,413] if c["body"] else [400] if c["query"] else []),*([401,429] if c["scope"] else []),*c["errors"]]
            operation={"tags":[title],"summary":c["name"],"operationId":c["name"].lower().replace(",","").replace(" ","_"),"parameters":[{"name":n,"in":"path","required":True,"description":PLACES[n],"schema":{"type":"string"}} for n in places(c["path"])]+[{"name":n,"in":"query","description":s["description"],"schema":{k:v for k,v in s.items() if k!="description"}} for n,s in c["query"]],
                "responses":{**answers,**{str(e):{"description":ERRORS[e],"content":{"application/json":{"schema":ref("Error")}}} for e in sorted(set(codes))}}}
            if c["about"]: operation["description"]=c["about"]
            if c["scope"]: operation["x-permission"]=c["scope"]
            else: operation["security"]=[]
            if c["body"]: operation["requestBody"]={"required":True,"content":{"application/json":{"schema":{**group(c["body"]),"required":list(c["needs"]),"additionalProperties":False} if c["needs"] else {**group(c["body"]),"additionalProperties":False},"example":c["sends"]}}}
            paths.setdefault(c["path"],{})[c["method"].lower()]=operation
    return {"openapi":"3.1.0","info":{"title":"MallardDesk API","version":"1","description":"Projects, tasks, requests, sprints and documentation of one workspace. Owners and admins create a token under Connected apps."},
        "servers":[{"url":base+"/api/v1"}],"security":[{"token":[]}],"tags":[{"name":t,**({"description":about} if about else {})} for t,about,_ in GROUPS],"paths":paths,
        "components":{"securitySchemes":{"token":{"type":"http","scheme":"bearer"}},"schemas":SCHEMAS}}

def kind(schema):
    """A schema's type in words."""
    if "$ref" in schema: return schema["$ref"].rpartition("/")[2]
    names=schema["type"] if isinstance(schema["type"],list) else [schema["type"]]
    words=[{"integer":"number","boolean":"true or false","array":"list","string":"date" if schema.get("format")=="date" else "date and time" if schema.get("format")=="date-time" else "text"}.get(n,n) for n in names]
    return ", ".join(schema["enum"][:-1])+" or "+schema["enum"][-1] if "enum" in schema else " or ".join(words)

def rows(properties,needs=()): return [(name,kind(s),name in needs,s.get("description","")) for name,s in properties.items()]

def example(c,base):
    path=c["path"]
    for name,value in (("project_id","4"),("task_id","128"),("sprint_id","7"),("page_id","9"),("provider","github")): path=path.replace("{"+name+"}",value)
    lines=[f"curl {'' if c['method']=='GET' else '-X '+c['method']+' '}{base}/api/v1{path}"]
    if c["scope"]: lines.append('-H "Authorization: Bearer $TOKEN"')
    if c["sends"]: lines+=['-H "Content-Type: application/json"',"-d '"+json.dumps(c["sends"],ensure_ascii=False)+"'"]
    return " \\\n  ".join(lines)

@login_required
@require_safe
def page(request):
    base=request.build_absolute_uri("/").rstrip("/")
    groups=[(title,about,[{**c,"places":[(n,PLACES[n]) for n in places(c["path"])],"query_rows":rows(dict(c["query"])),"body_rows":rows(c["body"] or {},c["needs"]),"curl":example(c,base),"json":json.dumps(c["answer"],indent=2,ensure_ascii=False) if c["answer"] else "","schema":(c["returns"][0] if isinstance(c["returns"],list) else c["returns"])} for c in calls]) for title,about,calls in GROUPS]
    return render(request,"api.html",{"base":base+"/api/v1","groups":groups,"scopes":SCOPES.items(),"errors":ERRORS.items(),"schemas":[(name,rows(s["properties"])) for name,s in SCHEMAS.items() if name!="Error"]})

@require_safe
def document(request):
    answer=JsonResponse(openapi(request.build_absolute_uri("/").rstrip("/")),json_dumps_params={"indent":1,"ensure_ascii":False})
    # It holds nothing about this installation, so editors and tools elsewhere may load it.
    answer["Access-Control-Allow-Origin"]="*"
    return answer
