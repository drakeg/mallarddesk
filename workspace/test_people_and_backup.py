"""Email to people, assignment and order in the API, exports and backups."""
import gzip
import io
import json
import re
import smtplib
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone as tz
from pathlib import Path
from unittest import mock
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone
from . import backup, mail, post
from .ecosystem import ExternalReference
from .models import Attachment, Column, Comment, CustomField, KnowledgeDraft, KnowledgePage, KnowledgeRevision, MailChoice, Membership, Notification, Postbox, Project, ResetRequest, Restore, SavedFilter, SavedReply, Space, Sprint, Task, TaskEvent, TaskLink
from .tests import APIWorkBase, FakeServer

PASSWORD="Old-password-123!"

class PostBase(TestCase):
    def setUp(self):
        self.server=FakeServer()
        self.broken=None
        def sender(box):
            self.opened+=1
            if self.broken: raise self.broken
            return self.server
        self.opened=0
        for name,value in (("sender",sender),("close",lambda server:None)):
            patch=mock.patch.object(mail,name,value)
            patch.start()
            self.addCleanup(patch.stop)
        make=get_user_model().objects.create_user
        self.greg=get_user_model().objects.create_superuser("greg",email="greg@example.com",password=PASSWORD)
        self.ana=make("ana",email="ana@example.com",password=PASSWORD)
        self.space=Space.objects.create(name="Ops")
        for user in (self.greg,self.ana): Membership.objects.create(space=self.space,user=user,role="owner" if user==self.greg else "member")
        self.project=Project.objects.create(space=self.space,name="Map")
        self.task=Task.objects.create(project=self.project,title="Gates")
        self.setting={"address":"desk@lab.test","provider":"gmail","password":"abcd efgh"}
    def on(self):
        self.client.force_login(self.greg)
        self.assertRedirects(self.client.post("/settings/email/",self.setting),"/settings/email/")
        self.opened=0
        # Turned on a while ago.
        Postbox.objects.update(since=timezone.now()-timedelta(days=3))
    def tell(self,user,text,ago=timedelta(minutes=5)):
        item=Notification.objects.create(user=user,text=text,url=f"/projects/{self.project.pk}/tasks/{self.task.pk}/")
        Notification.objects.filter(pk=item.pk).update(created=timezone.now()-ago)
        return item
    def sent(self):
        found,self.server.sent=self.server.sent,[]
        return found
    def run_mail(self):
        mail.run()
        return self.sent()

class NotificationEmailTests(PostBase):
    def test_only_the_site_administrator_sets_it_up(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get("/settings/email/").status_code,403)
        self.assertEqual(self.client.post("/settings/email/",self.setting).status_code,403)
        self.assertEqual(self.client.post("/settings/email/",{"off":"1"}).status_code,403)
        self.on()
        box=Postbox.objects.get()
        self.assertEqual((mail.unseal(box.password),box.smtp_host,box.site),("abcdefgh","smtp.gmail.com","http://testserver"))
        self.assertNotContains(self.client.get("/settings/email/"),"abcd")
        # The saved password never goes to another server.
        moved=self.client.post("/settings/email/",{**self.setting,"password":"","provider":"other","smtp_host":"mail.evil.test"})
        self.assertContains(moved,"Type the password again")
        self.client.post("/settings/email/",{"test":"1"})
        self.assertEqual(self.sent()[0]["To"],"greg@example.com")
        self.client.post("/settings/email/",{"off":"1"})
        self.assertFalse(Postbox.objects.exists())
    def test_a_burst_is_one_email_and_goes_once(self):
        self.on()
        first=self.tell(self.ana,"greg assigned you MAP-1 Gates")
        self.tell(self.ana,"greg mentioned you on MAP-1 Gates")
        self.tell(self.greg,"Just now",ago=timedelta(seconds=10))
        note,=self.run_mail()
        text=note.get_content()
        self.assertEqual((note["To"],note["Subject"],note["Auto-Submitted"]),("ana@example.com","2 new notifications","auto-generated"))
        self.assertIn(f"http://testserver/notifications/{first.pk}/",text)
        self.assertEqual(self.run_mail(),[])
        self.tell(self.ana,"One more\r\nBcc: x@evil.test")
        note,=self.run_mail()
        self.assertEqual((note["Subject"],note["Bcc"]),("One more Bcc: x@evil.test",None))
    def test_what_is_read_old_or_without_an_address_is_not_sent(self):
        self.on()
        Notification.objects.filter(pk=self.tell(self.ana,"Read").pk).update(read=True)
        self.tell(self.ana,"Before email was on",ago=timedelta(days=4))
        nobody=get_user_model().objects.create_user("nobody")
        gone=get_user_model().objects.create_user("gone",email="gone@example.com",is_active=False)
        for user in (nobody,gone): self.tell(user,"Hello")
        self.assertFalse(post.due())
        self.assertEqual(self.run_mail(),[])
        self.assertEqual(self.opened,0)
    def test_each_person_chooses(self):
        self.on()
        self.client.force_login(self.ana)
        self.assertContains(self.client.get("/account/"),"Email me my notifications")
        self.tell(self.ana,"Before")
        self.client.post("/account/",{"form":"email","how":"off"})
        self.assertEqual(self.run_mail(),[])
        self.client.post("/account/",{"form":"email","how":"each"})
        # What came in meanwhile doesn't follow.
        self.assertEqual(self.run_mail(),[])
        self.client.post("/account/",{"form":"email","how":"nonsense"})
        self.assertEqual(MailChoice.objects.get().how,"each")
    def test_once_a_day_in_the_morning(self):
        self.on()
        at=lambda day,hour:datetime(2027,3,day,hour,tzinfo=tz.utc)
        Postbox.objects.update(since=at(1,0))
        choice=MailChoice.objects.create(user=self.ana,how="daily",since=at(1,12))
        for n,when in enumerate((at(1,13),at(1,20))): Notification.objects.filter(pk=self.tell(self.ana,f"N{n}").pk).update(created=when)
        def run(moment):
            with mock.patch("django.utils.timezone.now",return_value=moment): return self.run_mail()
        self.assertEqual(run(at(1,21)),[])
        self.assertEqual(run(at(2,7)),[])
        self.assertEqual(run(at(2,9))[0]["Subject"],"2 new notifications")
        Notification.objects.filter(pk=self.tell(self.ana,"Later").pk).update(created=at(2,10))
        self.assertEqual(run(at(2,12)),[])
        self.assertEqual(len(run(at(3,8))),1)
    def test_stopping_from_the_email_takes_a_click(self):
        self.on()
        self.tell(self.ana,"Hello")
        address=self.run_mail()[0]["List-Unsubscribe"].strip("<>").removeprefix("http://testserver")
        self.client.logout()
        self.assertContains(self.client.get(address),"Stop emails?")
        self.assertEqual(MailChoice.objects.get().how,"each")
        self.assertContains(self.client.post(address),"Emails are off")
        self.assertEqual(MailChoice.objects.get().how,"off")
        self.assertEqual(self.client.post(address[:-4]+"xxx/").status_code,404)
    def test_failures(self):
        self.on()
        self.tell(self.ana,"One")
        self.tell(self.greg,"Two")
        self.server.answer=smtplib.SMTPRecipientsRefused({"x":(451,b"Try again later")})
        self.run_mail()
        self.assertEqual(Notification.objects.filter(emailed=True).count(),0)
        self.server.answer=smtplib.SMTPRecipientsRefused({"x":(550,b"No such user")})
        MailChoice.objects.update(retry_at=None)
        self.run_mail()
        self.assertEqual(Notification.objects.filter(emailed=True).count(),2)
        self.client.force_login(self.ana)
        self.assertContains(self.client.get("/account/"),"No such user")
        # When the mailbox itself fails, nothing is lost and the administrator hears of it in the app.
        self.server.answer,self.broken=None,mail.Trouble("It said no.")
        self.tell(self.ana,"Three")
        for _ in range(3):
            Postbox.objects.update(retry_at=None)
            self.run_mail()
        self.assertTrue(self.greg.notifications.filter(text__contains="It said no.",url="/settings/email/").exists())
        self.assertFalse(self.ana.notifications.filter(text__contains="It said no.").exists())
        self.broken=None
        Postbox.objects.update(retry_at=None)
        self.assertEqual(len(self.run_mail()),1)
        self.assertEqual((Postbox.objects.get().problem,Postbox.objects.get().busy),("",None))
    def test_two_at_once_send_it_once(self):
        self.on()
        self.tell(self.ana,"Hello")
        Postbox.objects.update(busy=timezone.now()+timedelta(minutes=1))
        self.assertEqual(self.run_mail(),[])

class PasswordTests(PostBase):
    def ask(self,who):
        self.client.logout()
        answer=self.client.post("/password/forgot/",{"who":who},HTTP_HOST="testserver")
        self.assertRedirects(answer,"/password/sent/")
    def link(self,note): return re.search(r"http://testserver(/password/\S+)",note.get_content())[1]
    def test_without_email_it_says_whom_to_ask(self):
        self.assertContains(self.client.get("/login/"),"/password/forgot/")
        self.assertContains(self.client.get("/password/forgot/"),"Ask the person who runs it")
        self.client.post("/password/forgot/",{"who":"ana"})
        self.assertFalse(ResetRequest.objects.exists())
    def test_the_whole_way(self):
        self.on()
        other=self.client_class()
        other.force_login(self.ana)
        self.ask("ANA@example.com")
        self.assertContains(self.client.get("/password/sent/"),"data-mail")
        note,=self.run_mail()
        self.assertEqual(note["To"],"ana@example.com")
        address=self.link(note)
        new={"new_password1":"New-password-456!","new_password2":"New-password-456!"}
        page=self.client.get(address,follow=True)
        self.assertContains(page,"Choose a new password")
        self.assertContains(self.client.post(page.redirect_chain[-1][0],{"new_password1":"short","new_password2":"short"}),"at least 12")
        self.assertContains(self.client.post(page.redirect_chain[-1][0],new,follow=True),"Your new password is saved")
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.check_password("New-password-456!"))
        self.assertEqual(other.get("/account/").status_code,302)
        self.assertContains(self.client_class().get(address),"This link can't be used")
    def test_it_never_tells_who_has_an_account(self):
        self.on()
        get_user_model().objects.create_user("off",email="off@example.com",password=PASSWORD,is_active=False)
        for who in ("stranger","off","off@example.com"): self.ask(who)
        self.assertEqual(self.run_mail(),[])
        # The mail server was asked all the same, so it takes as long.
        self.assertEqual(self.opened,1)
        self.assertFalse(ResetRequest.objects.filter(ended=False).exists())
    def test_limits_and_old_requests(self):
        self.on()
        for _ in range(5): self.ask("ana")
        self.assertEqual(ResetRequest.objects.filter(user=self.ana).count(),3)
        ResetRequest.objects.update(created=timezone.now()-timedelta(hours=3))
        self.assertEqual(self.run_mail(),[])
        with mock.patch.object(post,"RESET_HOURLY_ALL",1):
            self.ask("ana")
            self.ask("greg")
        self.assertFalse(ResetRequest.objects.filter(user=self.greg).exists())
    def test_links_go_to_the_saved_address(self):
        self.on()
        Postbox.objects.update(site="https://desk.example.com")
        self.ask("ana")
        self.assertIn("https://desk.example.com/password/",self.run_mail()[0].get_content())
    def test_a_preview_sends_nothing(self):
        self.on()
        with mock.patch.object(mail,"possible",lambda:False):
            self.client.logout()
            self.client.post("/password/forgot/",{"who":"ana"})
            self.assertFalse(ResetRequest.objects.exists())

class AssignAndOrderTests(APIWorkBase):
    def setUp(self):
        super().setUp()
        self.pat=get_user_model().objects.create_user("pat",email="pat@example.com",first_name="Pat")
        Membership.objects.create(space=self.space,user=self.pat,role="member")
        self.stranger=get_user_model().objects.create_user("stranger")
        self.elsewhere=Space.objects.create(name="Elsewhere")
        Membership.objects.create(space=self.elsewhere,user=self.stranger,role="owner")
    def change(self,task,**body): return self.call("patch",f"tasks/{task['id']}/",body)
    def test_members(self):
        status,got=self.call("get","members/")
        names={m["username"]:m for m in got["items"]}
        self.assertEqual((status,names["pat"]["name"],names["pat"]["role"]),(200,"Pat","member"))
        self.assertNotIn("stranger",names)
        self.assertNotIn("example.com",json.dumps(got))
        self.assertEqual(self.call("get","members/",auth={"HTTP_AUTHORIZATION":"Bearer x"})[0],401)
        self.assertEqual(self.call("get","members/",auth=self.connect("Docs","knowledge:read"))[0],401)
    def test_assign_and_due(self):
        made=self.make(assignee_id=str(self.pat.pk),due="2027-01-15")[1]["item"]
        self.assertEqual((made["assignee_id"],made["due"]),(str(self.pat.pk),"2027-01-15"))
        self.assertEqual(self.pat.notifications.get().text,f"Paperclip assigned you {made['key']} New")
        self.change(made,assignee_id=self.pat.pk,title="Renamed")
        self.assertEqual(self.pat.notifications.count(),1)
        found=lambda who:[t["id"] for t in self.call("get",f"tasks/?assignee_id={who}")[1]["items"]]
        self.assertIn(made["id"],found(self.pat.pk))
        cleared=self.change(made,assignee_id=None,due=None)[1]["item"]
        self.assertEqual((cleared["assignee_id"],cleared["due"]),(None,None))
        self.assertIn(made["id"],found("none"))
        for bad in ({"assignee_id":self.stranger.pk},{"assignee_id":"x"},{"assignee_id":True},{"due":"tomorrow"},{"due":"20270115"},{"due":5},{"due":"2027-02-30"}):
            with self.subTest(bad): self.assertEqual(self.change(made,**bad)[0],400)
        self.assertEqual(self.call("get","tasks/?assignee_id=x")[0],400)
    def test_order(self):
        Task.objects.filter(project=self.project).delete()
        a,b,c=(self.make(title=t)[1]["item"] for t in "abc")
        def listed(limit=100):
            out,after=[],"0"
            while after:
                got=self.call("get",f"tasks/?project_id={self.project.pk}&order=backlog&limit={limit}&after={after}")[1]
                out+=[t["title"] for t in got["items"]]
                after=got["next_after"]
            return "".join(out)
        self.assertEqual(listed(),"abc")
        status,moved=self.change(c,before_id=a["id"])
        self.assertEqual((status,listed(),listed(1),moved["item"]["updated_at"]),(200,"cab","cab",c["updated_at"]))
        self.assertFalse(TaskEvent.objects.filter(action="Updated via Paperclip").exists())
        self.change(c,after_id=b["id"],priority="high")
        self.assertEqual(listed(),"abc")
        self.make(title="d",after_id=a["id"])
        self.assertEqual(listed(2),"adbc")
        other=Task.objects.create(project=Project.objects.create(space=self.elsewhere,name="Theirs"),title="x")
        for bad in ({"before_id":a["id"],"after_id":b["id"]},{"before_id":other.pk},{"before_id":c["id"]},{"after_id":None},{"after_id":"x"}):
            with self.subTest(bad): self.assertEqual(self.change(c,**bad)[0],400)
        self.assertEqual(listed(),"adbc")
        for bad in ("order=backlog",f"order=x&project_id={self.project.pk}",f"order=backlog&project_id={self.project.pk}&after=x.1"):
            with self.subTest(bad): self.assertEqual(self.call("get","tasks/?"+bad)[0],400)

class BackupTests(TestCase):
    def setUp(self):
        make=get_user_model().objects.create_user
        self.greg=get_user_model().objects.create_superuser("greg",email="greg@example.com")
        self.pat,self.left=make("pat",email="pat@example.com"),make("left",email="left@example.com")
        self.space=Space.objects.create(name="Mad Mallard")
        for user,role in ((self.greg,"owner"),(self.pat,"member")): Membership.objects.create(space=self.space,user=user,role=role)
        self.work=Project.objects.create(space=self.space,name="Campground App")
        self.desk=Project.objects.create(space=self.space,name="Support",kind="desk",portal="front-desk-1")
        doing=Column.objects.create(project=self.work,name="Building",category="doing",position=0)
        Column.objects.create(project=self.work,name="Shipped",category="done",position=1)
        rig=CustomField.objects.create(project=self.work,name="Rig",kind="choice",options=["Van","Trailer"])
        sprint=Sprint.objects.create(project=self.work,name="January",starts="2027-01-04",ends="2027-01-15",state="active",committed={"points":3,"items":1})
        # The child is older than its epic.
        self.story=Task.objects.create(project=self.work,title="Map",type="story",points=3,sprint=sprint,status="doing",column=doing,assignee=self.pat,reporter=self.left,custom={rig.key:"Van"},due="2027-01-10")
        epic=Task.objects.create(project=self.work,title="Arrivals",type="epic")
        Task.objects.filter(pk=self.story.pk).update(parent=epic,updated="2026-05-05T05:05Z")
        TaskLink.objects.create(source=self.story,target=Task.objects.create(project=self.work,title="Pay"),kind="blocks")
        ExternalReference.objects.create(task=self.story,provider="github",external_id="88")
        event=TaskEvent.objects.create(task=self.story,actor=self.left,action="Created")
        TaskEvent.objects.filter(pk=event.pk).update(created="2026-04-04T04:04Z")
        self.request=Task.objects.create(project=self.desk,title="Gate code",customer="Ana",customer_email="ana@example.com",rating="good")
        self.parent=KnowledgePage.objects.create(project=self.work,title="Runbook")
        self.page=KnowledgePage.objects.create(project=self.work,title="Gates",parent=self.parent,public=True)
        self.page.tasks.add(self.story)
        self.data=b"\x89PNG\r\n\x1a\n"+bytes(range(256))*4000
        self.picture=Attachment.objects.create(project=self.work,page=self.page,author=self.greg,name="map.png",kind="image/png",size=len(self.data),data=self.data)
        self.page.body=f"See ![](/projects/{self.work.pk}/knowledge/files/{self.picture.pk}/) and /projects/{self.work.pk}/tasks/{self.story.pk}/, not https://old.example.com/projects/{self.work.pk}/tasks/{self.story.pk}/. Émile 🦆"
        self.page.save()
        KnowledgeRevision.objects.create(page=self.page,version=1,title="Gates",body="First",author="greg")
        KnowledgeDraft.objects.create(project=self.work,page=self.page,author=self.pat,title="Secret draft")
        Attachment.objects.create(project=self.work,author=self.pat,name="draft-only.txt",size=1,data=b"x")
        said=Comment.objects.create(task=self.request,author=self.left,body="Try 4711",public=True)
        Comment.objects.filter(pk=said.pk).update(created="2026-06-06T06:06Z")
        Attachment.objects.create(project=self.desk,task=self.request,comment=said,name="code.html",size=3,data=b"<b>")
        Comment.objects.create(page=self.page,app="Build helper",body="ok",external_id="r1")
        SavedReply.objects.create(project=self.desk,title="Hi",body="Hello {name}")
        SavedFilter.objects.create(project=self.work,user=self.pat,name="Mine",query=f"assignee={self.pat.pk}&epic={epic.pk}&{rig.key}=Van&due=late",shared=True)
        self.client.force_login(self.greg)
    def text(self,limit=backup.PIECE):
        out,start=[],None
        while start!="":
            piece,start=backup.piece(self.space,start or "",limit)
            out.append(piece)
        return "".join(out)
    def send(self,text,size=20):
        """As backup.js does: the header alone, then the rest in pieces."""
        rows=text.splitlines(keepends=True)
        job=self.client.post("/restore/",{"part":ContentFile(rows[0].encode(),"p"),"number":0}).json()
        for i in range(1,len(rows),size):
            if "error" in job: return job
            body=lambda:{"part":ContentFile("".join(rows[i:i+size]).encode(),"p"),"number":job["pieces"],"job":job["job"]}
            number=job["pieces"]
            self.client.post("/restore/",body())
            # The same piece again, after an answer that got lost.
            answer=self.client.post("/restore/",{**body(),"number":number}).json()
            job={**job,**answer}
        if "error" in job: return job
        for _ in range(20):
            end=self.client.post("/restore/",{"job":job["job"],"finish":1}).json()
            if end.get("done",True): return end
    def check(self,space):
        self.assertEqual(space.name,"Mad Mallard")
        work,desk=space.project_set.get(name="Campground App"),space.project_set.get(name="Support")
        story=work.task_set.get(title="Map")
        self.assertEqual((story.label,story.parent.title,story.sprint.name,story.place.name,story.assignee,story.due.isoformat(),story.updated.year,story.updated.month),(self.story.label,"Arrivals","January","Building",self.pat,"2027-01-10",2026,5))
        self.assertEqual([(f.name,v) for f,v in __import__("workspace.custom",fromlist=["rows"]).rows(story)],[("Rig","Van")])
        self.assertEqual((story.links_out.get().target.title,story.external_references.get().external_id,story.events.get().created.month),("Pay","88",4))
        page=work.pages.get(title="Gates")
        picture=page.files.get()
        self.assertEqual((bytes(picture.data)==self.data,picture.size,picture.kind,page.parent.title,page.tasks.get()),(True,len(self.data),"image/png","Runbook",story))
        self.assertEqual(page.body,f"See ![](/projects/{work.pk}/knowledge/files/{picture.pk}/) and /projects/{work.pk}/tasks/{story.pk}/, not https://old.example.com/projects/{self.work.pk}/tasks/{self.story.pk}/. Émile 🦆")
        self.assertEqual((page.revisions.get().body,page.comments.get().app),("First","Build helper"))
        request=desk.task_set.get()
        self.assertEqual((request.customer_email,request.rating,request.comments.get().created.month,request.files.get().kind),("ana@example.com","good",6,""))
        # New tasks go on counting.
        self.assertEqual(Task.objects.create(project=work,title="Next").number,Project.objects.get(pk=self.work.pk).counter+1)
        mine=work.saved_filters.get()
        self.assertEqual(mine.query,f"assignee={self.pat.pk}&epic={story.parent_id}&{work.custom_fields.get().key}=Van&due=late")
        self.assertEqual(desk.replies.get().title,"Hi")
        return work,desk,request
    def test_there_and_back(self):
        # Small pieces, so that every way of going on is used.
        text=self.text(limit=900)
        self.assertEqual(sorted(text.splitlines()[1:]),sorted(self.text().splitlines()[1:]))
        for secret in ("Secret draft","draft-only","pat@example.com","left@example.com"): self.assertNotIn(secret,text)
        end=self.send(text)
        self.assertTrue(end["done"],end)
        space=Space.objects.exclude(pk=self.space.pk).get()
        _,desk,request=self.check(space)
        self.assertEqual(dict(Membership.objects.filter(space=space).values_list("user__username","role")),{"greg":"owner","pat":"member"})
        # The original keeps its public links, so the copy has its own.
        self.assertNotEqual(desk.portal,"front-desk-1")
        self.assertNotEqual(request.track,self.request.track)
        self.assertEqual((end["url"],end["missing"],Restore.objects.count(),self.space.project_set.count()),(f"/spaces/{space.pk}/",[],0,2))
    def test_on_another_site(self):
        text,track=self.text(),self.request.track
        self.space.delete()
        self.left.delete()
        get_user_model().objects.filter(pk=self.pat.pk).update(email="someone-else@example.com")
        end=self.send(text)
        self.assertEqual(end["missing"],["pat"])
        space=Space.objects.get()
        self.assertEqual(Membership.objects.get(space=space).user,self.greg)
        request=Task.objects.get(title="Gate code")
        self.assertEqual((request.track,request.project.portal,request.comments.get().app),(track,"front-desk-1","left"))
        self.assertEqual(Task.objects.get(title="Map").events.get().action,"left: Created")
        self.assertIsNone(Task.objects.get(title="Map").assignee)
    def test_commands(self):
        with tempfile.TemporaryDirectory() as folder:
            out=io.StringIO()
            call_command("backup",folder,stdout=out)
            path,=Path(folder).iterdir()
            self.assertTrue(path.name.endswith(".jsonl.gz"))
            call_command("restore",str(path),owner="greg",stdout=out)
            self.check(Space.objects.exclude(pk=self.space.pk).get())
            short=Path(folder)/"short.gz"
            short.write_bytes(path.read_bytes()[:-400])
            with self.assertRaises(CommandError): call_command("restore",str(short),owner="greg")
            with self.assertRaises(CommandError): call_command("restore",str(path),owner="nobody")
            self.assertEqual(Space.objects.count(),2)
    def test_damaged_files_leave_nothing(self):
        rows=self.text().splitlines(keepends=True)
        at=next(i for i,r in enumerate(rows) if '"t":"task"' in r)
        def swapped(**more): return "".join([*rows[:at],json.dumps({**json.loads(rows[at]),**more})+"\n",*rows[at+1:]])
        for name,text in (("no end","".join(rows[:-1])),("no header","".join(rows[1:])),("nonsense","hello\n"),("newer",json.dumps({"mallarddesk":"backup","version":99})+"\n"),("status",swapped(status="x")),("number",swapped(number=-4)),("type",swapped(t="user")),("id",swapped(id=None)),("twice","".join([*rows[:at+1],rows[at],*rows[at+1:]])),("bad json","".join(rows[:3])+"{\n")):
            with self.subTest(name):
                self.assertIn("error",self.send(text))
                self.assertEqual((Space.objects.count(),Restore.objects.count()),(1,0))
    def test_a_file_is_what_its_bytes_say(self):
        text=self.text().replace('"name":"code.html"','"name":"code.html","kind":"text/html"')
        self.send(text)
        self.assertEqual(set(Attachment.objects.filter(name="code.html").values_list("kind",flat=True)),{""})
    def test_who_may(self):
        address=f"/spaces/{self.space.pk}/backup/"
        answer=self.client.get(address)
        self.assertEqual((answer.status_code,answer["X-Next"]),(200,""))
        for bad in ("x","99.0.0","1.2","-1.0.0"): self.assertEqual(self.client.get(address,{"from":bad}).status_code,400)
        job=self.client.post("/restore/",{"part":ContentFile(self.text().splitlines()[0].encode(),"p"),"number":0}).json()["job"]
        for user,status in ((self.pat,403),(self.left,404)):
            self.client.force_login(user)
            self.assertEqual(self.client.get(address).status_code,status)
            self.assertEqual(self.client.get(f"/projects/{self.work.pk}/export/tasks/").status_code,status)
            self.assertEqual(self.client.get(f"/projects/{self.work.pk}/export/pages/").status_code,status)
            self.assertEqual(self.client.get("/restore/").status_code,403)
            self.assertEqual(self.client.post("/restore/",{"job":job,"stop":1}).status_code,403)
        other=get_user_model().objects.create_superuser("other")
        self.client.force_login(other)
        self.assertEqual(self.client.post("/restore/",{"job":job,"stop":1}).status_code,400)
        self.assertEqual(Restore.objects.count(),1)
        self.client.force_login(self.greg)
        self.assertEqual(self.client.post("/restore/",{"job":job,"stop":1}).json(),{"stopped":True})
        self.assertEqual(Space.objects.count(),1)
    def test_exports(self):
        import csv
        Task.objects.filter(pk=self.request.pk).update(title="=HYPERLINK(1)")
        answer=self.client.get(f"/projects/{self.desk.pk}/export/tasks/")
        rows=list(csv.DictReader(io.StringIO(answer.content.decode("utf-8-sig"))))
        self.assertEqual((rows[0]["Title"],rows[0]["Customer"],rows[0]["Rating"]),("'=HYPERLINK(1)","Ana","Good"))
        rows=list(csv.DictReader(io.StringIO(self.client.get(f"/projects/{self.work.pk}/export/tasks/").content.decode("utf-8-sig"))))
        row=next(r for r in rows if r["Title"]=="Map")
        self.assertEqual((row["Status"],row["Assignee"],row["Points"],row["Sprint"],row["Rig"],row["Part of"]),("Building","pat","3","January","Van",self.story.label.replace("1","2")))
        KnowledgePage.objects.create(project=self.work,title="../../Gates")
        KnowledgePage.objects.create(project=self.work,title="runbook",archived=timezone.now())
        packed=zipfile.ZipFile(io.BytesIO(self.client.get(f"/projects/{self.work.pk}/export/pages/").content))
        self.assertEqual(sorted(packed.namelist()),["-..-Gates.md","Archived/runbook (2).md","Runbook.md","Runbook/Gates.md"])
        self.assertIn("# Gates\n\nSee",packed.read("Runbook/Gates.md").decode())
        with mock.patch("workspace.export.HOSTED_LIMIT",10), self.settings(HOSTED=True):
            self.assertRedirects(self.client.get(f"/projects/{self.work.pk}/export/pages/"),f"/spaces/{self.space.pk}/settings/")
