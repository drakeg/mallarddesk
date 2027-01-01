"""The main workflows in a real browser. Run with: python manage.py test browser --pattern checks.py

Set SCREENSHOTS to a folder to keep a picture of each page, on a desktop and a phone size.
"""
import os
from datetime import timedelta
from pathlib import Path
from django.utils import timezone
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from playwright.sync_api import expect, sync_playwright
from workspace.models import Attachment, Comment, CustomField, Installation, KnowledgePage, Mail, MailChoice, Mailbox, Membership, Postbox, Project, Space, Sprint, Task

# Playwright runs an event loop in this thread, which Django would otherwise take for asynchronous code.
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"]="true"
SIZES={"desktop":{"width":1280,"height":800},"phone":{"width":390,"height":844}}
PASSWORD="Browser-check-987!"

class BrowserChecks(StaticLiveServerTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.playwright=sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        cls.browser=cls.playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)
    def setUp(self):
        self.problems=[]
        self.page=self.visitor()
    def visitor(self,size="desktop"):
        """A new person with an own browser: no cookies of anyone else."""
        context=self.browser.new_context(viewport=SIZES[size],base_url=self.live_server_url)
        context.set_default_timeout(10_000)
        self.addCleanup(context.close)
        folder=os.environ.get("SCREENSHOTS")
        if folder:
            # If a check fails, this shows every step. Open it with: python -m playwright show-trace <file>
            context.tracing.start(screenshots=True,snapshots=True)
            self.people=getattr(self,"people",0)+1
            self.addCleanup(context.tracing.stop,path=f"{folder}/traces/{self._testMethodName}-{self.people}.zip")
        page=context.new_page()
        page.on("pageerror",lambda e:self.problems.append(f"{page.url}: {e}"))
        page.on("console",lambda m:self.problems.append(f"{page.url}: {m.text}") if m.type=="error" else None)
        page.on("response",lambda r:self.problems.append(f"{r.url}: {r.status}") if r.status>=500 else None)
        page.on("dialog",lambda d:d.accept())
        return page
    def tearDown(self): self.assertEqual(self.problems,[])
    def look(self,page,name,size):
        """What every page must do: show its heading at once, and never scroll sideways."""
        heading=page.locator("h1").first.bounding_box()
        self.assertTrue(heading and heading["y"]+heading["height"]<=SIZES[size]["height"],f"{name} on a {size}: the heading is out of view")
        wide=page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
        self.assertLessEqual(wide,0,f"{name} on a {size}: the page scrolls sideways by {wide}px")
        folder=os.environ.get("SCREENSHOTS")
        if folder:
            Path(folder).mkdir(parents=True,exist_ok=True)
            page.screenshot(path=f"{folder}/{name}-{size}.png",full_page=True)
    def set_up(self):
        Installation.objects.update_or_create(pk=1,defaults={"initialized":False})
        self.page.goto("/")
        for label,value in (("Username","greg"),("Email","greg@example.com"),("Workspace name","Mad Mallard")): self.page.get_by_label(label).fill(value)
        for box in self.page.locator("input[type=password]").all(): box.fill(PASSWORD)
        self.page.locator("main form button").last.click()
        expect(self.page.get_by_role("heading",name="Mad Mallard")).to_be_visible()
        return Space.objects.get()

    def test_first_run_then_sign_in(self):
        self.set_up()
        other=self.visitor("phone")
        other.goto("/")
        other.get_by_label("Username").fill("greg")
        other.get_by_label("Password").fill(PASSWORD)
        self.assertTrue(other.get_by_role("button",name="Sign in").is_visible())
        other.get_by_role("button",name="Sign in").click()
        expect(other.get_by_role("heading",name="Overview")).to_be_visible()

    def test_board_and_own_fields(self):
        project=Project.objects.create(space=self.set_up(),name="Campground App")
        task=Task.objects.create(project=project,title="Map of sites",status="todo")
        page=self.page
        page.goto(f"/projects/{project.pk}/")
        page.get_by_role("link",name="Map of sites").focus()
        page.keyboard.press("Alt+ArrowRight")
        expect(page.locator(".lane[data-status=doing] .card")).to_have_count(1)
        page.goto(f"/projects/{project.pk}/settings/")
        page.get_by_label("Name of a new field").fill("Size")
        page.get_by_label("Type of the new field").select_option("choice")
        page.get_by_label("Choices of the new field").fill("Small, Large")
        page.get_by_role("button",name="Save fields").click()
        expect(page.get_by_label("Name of field 1")).to_have_value("Size")
        page.goto(f"/projects/{project.pk}/tasks/{task.pk}/")
        with page.expect_navigation(): page.get_by_label("Size").select_option("Large")
        expect(page.get_by_label("Size")).to_have_value("Large")
        page.goto(f"/projects/{project.pk}/")
        page.get_by_text("Filter",exact=True).click()
        page.locator("select[aria-label=Size]").select_option("Small")
        page.locator(".filters button").first.click()
        expect(page.get_by_text("No tasks match.")).to_be_visible()

    def test_request_from_form_to_rating(self):
        space=self.set_up()
        desk=Project.objects.create(space=space,name="Customer Support",kind="desk",portal="front-desk")
        CustomField.objects.create(project=desk,name="Site number",kind="number",ask="required")
        customer=self.visitor("phone")
        customer.goto("/help/front-desk/")
        self.look(customer,"request-form","phone")
        for label,value in (("Your name","Pat"),("Your email","pat@example.com"),("What do you need","The gate code doesn't work"),("Details","It blinks red."),("Site number","14")): customer.get_by_label(label).fill(value)
        customer.get_by_role("button",name="Send request").click()
        expect(customer.get_by_text("We have your request.")).to_be_visible()
        request=Task.objects.get()
        page=self.page
        page.goto(f"/projects/{desk.pk}/tasks/{request.pk}/")
        expect(page.get_by_label("Site number")).to_have_value("14")
        page.get_by_label("Reply or note").fill("Try 4711 now.")
        page.get_by_role("button",name="Reply to customer").click()
        expect(page.get_by_text("Try 4711 now.")).to_be_visible()
        # A field only saves itself once the page's scripts have run.
        page.wait_for_load_state()
        with page.expect_navigation(): page.locator("#f-status").select_option("done")
        customer.reload()
        customer.get_by_label("Not good").check()
        customer.get_by_label("Anything to add?").fill("It took a while.")
        self.look(customer,"rate","phone")
        customer.get_by_role("button",name="Send rating").click()
        expect(customer.get_by_text("Thank you. You can still change")).to_be_visible()
        page.reload()
        expect(page.locator(".fields .rating")).to_have_text("Not good")

    def test_setting_up_email(self):
        desk=Project.objects.create(space=self.set_up(),name="Customer Support",kind="desk")
        page=self.page
        page.goto(f"/projects/{desk.pk}/settings/")
        page.get_by_role("link",name="Set up email").click()
        page.get_by_label("Address that customers write to").fill("help@example.com")
        page.get_by_label("App password").fill("abcd efgh")
        self.look(page,"email-new","desktop")
        page.get_by_label("Where the mailbox is").select_option("other")
        page.get_by_text("More options").click()
        # Refused without a connection, because it is this computer's own network.
        page.get_by_label("SMTP server").fill("127.0.0.1")
        page.get_by_label("IMAP server").fill("127.0.0.1")
        page.get_by_role("button",name="Test and turn on").click()
        expect(page.get_by_role("alert")).to_contain_text("private network")
        expect(page.get_by_label("SMTP server")).to_be_visible()
        page.set_viewport_size(SIZES["phone"])
        self.look(page,"email-refused","phone")
        self.assertFalse(Mailbox.objects.exists())

    def test_backup_and_restore(self):
        space=self.set_up()
        work=Project.objects.create(space=space,name="Campground App")
        page=KnowledgePage.objects.create(project=work,title="Site map",body="Émile 🦆")
        # Larger than one piece, so that it travels in several.
        data=os.urandom(3_900_000)
        Attachment.objects.create(project=work,page=page,name="map.bin",size=len(data),data=data)
        self.page.goto(f"/spaces/{space.pk}/settings/")
        with self.page.expect_download() as waiting: self.page.get_by_role("button",name="Download backup").click()
        file=waiting.value
        self.assertRegex(file.suggested_filename,r"^mad-mallard-[0-9-]+\.jsonl\.gz$")
        expect(self.page.get_by_text("Done. The file is")).to_be_visible()
        self.look(self.page,"backup-made","desktop")
        self.page.goto("/settings/")
        self.page.get_by_role("link",name="Restore from a file").click()
        self.page.set_viewport_size(SIZES["phone"])
        self.look(self.page,"restore","phone")
        self.page.set_viewport_size(SIZES["desktop"])
        self.page.get_by_label("Backup file").set_input_files(file.path())
        self.page.get_by_role("button",name="Restore").click()
        expect(self.page.get_by_text("“Mad Mallard” is restored.")).to_be_visible()
        self.look(self.page,"restored","desktop")
        made=Space.objects.exclude(pk=space.pk).get()
        found=Attachment.objects.get(project__space=made)
        self.assertEqual((bytes(found.data)==data,found.page.body),(True,"Émile 🦆"))
        self.page.get_by_role("link",name="Open it").click()
        expect(self.page.get_by_text("Campground App").last).to_be_visible()

    def test_forgotten_password(self):
        self.set_up()
        # Set up, but at rest, so that no check tries to reach a mail server.
        Postbox.objects.create(provider="gmail",address="desk@example.com",username="desk@example.com",password="x",smtp_host="smtp.gmail.com",site=self.live_server_url,since=timezone.now(),busy=timezone.now()+timedelta(hours=1))
        for size in SIZES:
            other=self.visitor(size)
            other.goto("/")
            other.get_by_role("link",name="Forgot your password?").click()
            self.look(other,"password-forgot",size)
            other.get_by_label("Username or email").fill("greg")
            other.get_by_role("button",name="Send link").click()
            expect(other.get_by_role("heading",name="Check your email")).to_be_visible()
            self.look(other,"password-sent",size)
            from workspace.post import new_password
            user=Membership.objects.get().user
            address=new_password(Postbox.objects.get(),user).get_content().split("here:\n")[1].split("\n")[0]
            other.goto(address)
            self.look(other,"password-new",size)
            for box in other.locator("input[type=password]").all(): box.fill(f"Brand-new-{size}-1!")
            other.get_by_role("button",name="Save password").click()
            expect(other.get_by_text("Your new password is saved")).to_be_visible()
            other.get_by_label("Username").fill("greg")
            other.get_by_label("Password").fill(f"Brand-new-{size}-1!")
            self.look(other,"password-saved",size)
            other.get_by_role("button",name="Sign in").click()
            expect(other.get_by_role("heading",name="Overview")).to_be_visible()
            other.goto(address)
            self.look(other,"password-used",size)

    def test_api_page(self):
        self.set_up()
        self.page.goto("/api/")
        self.page.get_by_text("Change, start or complete a sprint").click()
        expect(self.page.get_by_text("next_sprint_id",exact=True).first).to_be_visible()
        for size,shape in SIZES.items():
            self.page.set_viewport_size(shape)
            self.look(self.page,"api-open",size)

    def test_every_page_on_both_sizes(self):
        space=self.set_up()
        work=Project.objects.create(space=space,name="Campground App")
        desk=Project.objects.create(space=space,name="Customer Support",kind="desk",portal="front-desk")
        user=Membership.objects.get().user
        for project in (work,desk):
            ask="optional" if project.desk else ""
            for n,(name,kind) in enumerate((("Site number","number"),("Rig","choice"),("Arrives","date"),("Paid","check"),("A field with a rather long name for it","text"))): CustomField.objects.create(project=project,name=name,kind=kind,position=n,ask=ask,options=["Van","Trailer","Fifth wheel"] if kind=="choice" else [])
        fields={p:{f.name:f.key for f in p.custom_fields.all()} for p in (work,desk)}
        sprint=Sprint.objects.create(project=work,name="January",starts="2027-01-04",ends="2027-01-15",state="active")
        task=Task.objects.create(project=work,title="Show the sites on a map",status="doing",assignee=user,points=3,sprint=sprint,custom={fields[work]["Rig"]:"Trailer",fields[work]["Arrives"]:"2027-01-10"})
        Task.objects.create(project=work,title="Pay at check-in",status="todo",priority="high",sprint=sprint)
        kept={fields[desk]["Site number"]:14,fields[desk]["Rig"]:"Fifth wheel",fields[desk]["Paid"]:True}
        for n,(title,rating,note) in enumerate((("The gate code doesn't work","good","Sorted in minutes, thank you."),("Charged twice","bad","It took three days."),("Wrong site on the map","good",""))): request=Task.objects.create(project=desk,title=title,customer="Pat Rowe",customer_email="pat@example.com",status="done",assignee=user,rating=rating,rating_note=note,rated="2026-12-30T12:00Z",custom=kept)
        Task.objects.filter(rating="good").update(rated=request.created)
        Task.objects.filter(rating="bad").update(rated=request.created)
        Task.objects.create(project=desk,title="Can I change my dates?",customer="Ana Cole",customer_email="ana@example.com")
        # The mailbox comes last, so that nothing waits and no page tries to reach a mail server.
        for n,(body,public,theirs,kind,ended) in enumerate((("The code from my email doesn't open it.",True,True,"in",False),("Please try 4711.",True,False,"reply",False),("Did that work?",True,False,"reply",True))):
            said=Comment.objects.create(task=request,body=body,public=public,from_customer=theirs,author=None if theirs else user)
            Mail.objects.create(project=desk,task=request,comment=said,kind=kind,message_id=f"<{n}@example.com>",sent=request.created,ended=ended,problem="The mail server said: No such user" if ended else "")
        Mailbox.objects.create(project=desk,provider="gmail",address="help@example.com",username="help@example.com",password="x",smtp_host="smtp.gmail.com",imap_host="imap.gmail.com",site="http://localhost",checked=timezone.now(),busy=timezone.now()+timedelta(hours=1))
        doc=KnowledgePage.objects.create(project=desk,title="Gate codes",body="Your code is on your **receipt**.",public=True)
        space.webhooks.create(url="https://paperclip.example.com/api/plugins/madmallard.mallarddesk/webhooks/changes",secret="x"*40,problem="It didn't answer within 3 seconds.",failing=request.created,retry_at=request.created)
        space.webhooks.create(url="https://example.com/changes",secret="x"*40,delivered=request.created)
        Postbox.objects.create(provider="gmail",address="desk@example.com",username="desk@example.com",password="x",smtp_host="smtp.gmail.com",site="http://localhost",since=timezone.now(),busy=timezone.now()+timedelta(hours=1),problem="smtp.gmail.com didn't answer in time.",retry_at=timezone.now())
        MailChoice.objects.create(user=user,how="daily")
        pages={"account":"/account/","workspace-settings":f"/spaces/{space.pk}/settings/","site-email":"/settings/email/","overview":"/","workspace":f"/spaces/{space.pk}/","apps":f"/spaces/{space.pk}/integrations/","site-settings":"/settings/","api":"/api/","email":f"/projects/{desk.pk}/email/"}
        for name,p in (("work",work),("desk",desk)): pages|={f"{name}-board":f"/projects/{p.pk}/?view=board",f"{name}-settings":f"/projects/{p.pk}/settings/",f"{name}-reports":f"/projects/{p.pk}/reports/",f"{name}-new":f"/projects/{p.pk}/new/",f"{name}-docs":f"/projects/{p.pk}/knowledge/"}
        pages|={"work-filters":f"/projects/{work.pk}/?{fields[work]['Rig']}=Trailer","backlog":f"/projects/{work.pk}/planning/","task":f"/projects/{work.pk}/tasks/{task.pk}/","desk-queue":f"/projects/{desk.pk}/","desk-resolved":f"/projects/{desk.pk}/?queue=resolved","request":f"/projects/{desk.pk}/tasks/{request.pk}/","doc":f"/projects/{desk.pk}/knowledge/{doc.pk}/","help":"/help/front-desk/","help-request":f"/help/request/{request.track}/","help-article":f"/help/front-desk/articles/{doc.pk}/"}
        for size,shape in SIZES.items():
            self.page.set_viewport_size(shape)
            for name,address in pages.items():
                with self.subTest(page=name,size=size):
                    response=self.page.goto(address)
                    self.assertEqual(response.status,200)
                    self.look(self.page,name,size)
