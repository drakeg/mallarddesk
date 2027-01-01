import json
from django.test import TestCase
from django.contrib.auth import get_user_model
from .models import Space, Membership, Project, Task
class WorkspaceTests(TestCase):
    def setUp(self):
        self.user=get_user_model().objects.create_user("member",password="test-password")
        self.space=Space.objects.create(name="Operations")
        self.membership=Membership.objects.create(space=self.space,user=self.user,role="member")
        self.project=Project.objects.create(space=self.space,name="Infrastructure")
        self.client.force_login(self.user)
    def test_create_and_move(self):
        self.assertEqual(self.client.post(f"/projects/{self.project.pk}/new/",{"title":"Backup","status":"todo","priority":"high"}).status_code,302)
        task=Task.objects.get()
        self.assertEqual(self.client.post(f"/projects/{self.project.pk}/tasks/{task.pk}/move/",{"status":"done"}).status_code,302)
        task.refresh_from_db()
        self.assertEqual(task.status,"done")
        self.assertContains(self.client.get(f"/projects/{self.project.pk}/"),"Backup")
    def test_isolation(self):
        other=Project.objects.create(space=Space.objects.create(name="Other"),name="Private")
        self.assertEqual(self.client.get(f"/projects/{other.pk}/").status_code,404)
    def test_viewer_cannot_write(self):
        self.membership.role="viewer"
        self.membership.save()
        self.assertEqual(self.client.post(f"/projects/{self.project.pk}/new/",{"title":"No"}).status_code,403)

    def test_workspace_creation_and_delegation(self):
        response=self.client.post("/spaces/new/",{"name":"New team"})
        self.assertEqual(response.status_code,302)
        space=Space.objects.get(name="New team")
        self.assertTrue(Membership.objects.filter(space=space,user=self.user,role="owner").exists())
        admin=get_user_model().objects.create_user("delegate")
        self.assertEqual(self.client.post(f"/spaces/{space.pk}/members/add/",{"username":"delegate","role":"admin"}).status_code,302)
        self.client.force_login(admin)
        self.assertEqual(self.client.post(f"/spaces/{space.pk}/projects/new/",{"name":"New project"}).status_code,302)
        other=get_user_model().objects.create_user("other")
        self.assertEqual(self.client.post(f"/spaces/{space.pk}/members/add/",{"username":"other","role":"admin"}).status_code,200)
        self.assertFalse(Membership.objects.filter(space=space,user=other).exists())
        owner=Membership.objects.get(space=space,user=self.user)
        self.assertEqual(self.client.post(f"/spaces/{space.pk}/members/{owner.pk}/remove/").status_code,403)
    def test_member_cannot_manage(self):
        self.assertEqual(self.client.post(f"/spaces/{self.space.pk}/projects/new/",{"name":"Forbidden"}).status_code,403)
        self.assertEqual(self.client.post(f"/spaces/{self.space.pk}/members/add/",{"username":"other","role":"viewer"}).status_code,403)

    def test_health(self):
        self.assertEqual(self.client.get("/health/").json(),{"status":"ok"})

class FirstRunTests(TestCase):
    def test_setup_creates_admin_and_closes(self):
        from .models import Installation
        Installation.objects.update_or_create(pk=1,defaults={"initialized":False})
        self.assertRedirects(self.client.get("/login/"),"/setup/")
        response=self.client.post("/setup/",{"username":"firstadmin","email":"admin@example.com","workspace_name":"My team","password1":"Strong-setup-987!","password2":"Strong-setup-987!"})
        user=get_user_model().objects.get(username="firstadmin")
        self.assertTrue(user.is_staff and user.is_superuser)
        self.assertTrue(Membership.objects.filter(user=user,role="owner",space__name="My team").exists())
        self.assertEqual(response.status_code,302)
        self.client.logout()
        self.assertRedirects(self.client.get("/setup/"),"/login/")
        self.assertEqual(self.client.post("/setup/",{"username":"second"}).status_code,302)
        self.assertEqual(get_user_model().objects.count(),1)
    def test_existing_account_blocks_setup(self):
        get_user_model().objects.create_user("existing")
        self.assertRedirects(self.client.get("/setup/"),"/login/")
    def test_invalid_password(self):
        from .models import Installation
        Installation.objects.update_or_create(pk=1,defaults={"initialized":False})
        self.assertEqual(self.client.post("/setup/",{"username":"first","email":"a@example.com","workspace_name":"Team","password1":"123","password2":"123"}).status_code,200)
        self.assertFalse(get_user_model().objects.exists())

class WorkbenchTests(TestCase):
    def test_overview_and_navigation_are_scoped(self):
        user=get_user_model().objects.create_user("workbench")
        space=Space.objects.create(name="Visible workspace")
        Membership.objects.create(space=space,user=user,role="owner")
        project=Project.objects.create(space=space,name="Visible project")
        Task.objects.create(project=project,title="Visible task")
        hidden=Space.objects.create(name="Hidden workspace")
        Project.objects.create(space=hidden,name="Hidden project")
        self.client.force_login(user)
        for url in ("/",f"/spaces/{space.pk}/",f"/projects/{project.pk}/"):
            response=self.client.get(url)
            self.assertContains(response,"Visible project")
            self.assertNotContains(response,"Hidden project")
            self.assertNotContains(response,"Hidden workspace")
        self.assertContains(self.client.get("/"),"Visible task")
class ConfigurationTests(TestCase):
    def test_configuration_requires_superuser_and_persists(self):
        from .models import SiteConfiguration
        user=get_user_model().objects.create_user("regular")
        self.client.force_login(user)
        self.assertEqual(self.client.get("/settings/").status_code,403)
        user.is_superuser=True
        user.save()
        self.assertEqual(self.client.post("/settings/",{"name":"Customer workspace","organization":"Customer","timezone":"UTC","contact_email":"admin@example.com"}).status_code,302)
        self.assertEqual(SiteConfiguration.objects.get(pk=1).name,"Customer workspace")

class InstallationDiagnosticsTests(TestCase):
    def test_database_failure_redirects_without_credentials(self):
        from unittest.mock import patch
        from django.db.utils import OperationalError
        with patch("workspace.views.setup_required",side_effect=OperationalError("private connection details")):
            self.assertRedirects(self.client.get("/"),"/installation/",fetch_redirect_response=False)
        with patch("workspace.install.installation_status",return_value="database_unavailable"):
            response=self.client.get("/installation/")
            self.assertContains(response,"database is unavailable",status_code=503)
            self.assertNotContains(response,"private connection details",status_code=503)
    def test_ready_diagnostics(self):
        from unittest.mock import patch
        with patch("workspace.install.installation_status",return_value="ready"):
            self.assertContains(self.client.get("/installation/"),"Database connection and schema are ready.")

class TaskMetadataTests(WorkspaceTests):
    def test_assignment_scope_and_order(self):
        outsider=get_user_model().objects.create_user("outsider")
        url=f"/projects/{self.project.pk}/new/"
        payload={"title":"Assigned","status":"todo","priority":"normal","assignee":outsider.pk}
        self.assertEqual(self.client.post(url,payload).status_code,200)
        self.assertFalse(Task.objects.exists())
        payload.update(assignee=self.user.pk,labels="ops")
        self.assertEqual(self.client.post(url,payload).status_code,302)
        task=Task.objects.get()
        other=Task.objects.create(project=self.project,title="Second",status="todo")
        self.client.post(f"/projects/{self.project.pk}/tasks/{other.pk}/move/",{"status":"todo","before":task.pk})
        task.refresh_from_db()
        other.refresh_from_db()
        self.assertLess(other.position,task.position)
        self.assertFalse(other.events.exists())
        self.assertContains(self.client.get(f"/projects/{self.project.pk}/?view=list&q=ops"),"Assigned")
        self.assertNotContains(self.client.get(f"/projects/{self.project.pk}/?view=list&q=ops"),"Second")
        self.membership.role="viewer"
        self.membership.save()
        self.assertContains(self.client.get(f"/projects/{self.project.pk}/tasks/{task.pk}/"),"Assigned")

class IntegrationAPITests(TestCase):
    def setUp(self):
        from .ecosystem import create_integration_token
        self.owner=get_user_model().objects.create_user('apiowner')
        self.space=Space.objects.create(name='API team')
        Membership.objects.create(user=self.owner, space=self.space, role='owner')
        self.project=Project.objects.create(space=self.space, name='Delivery')
        self.other=Project.objects.create(space=Space.objects.create(name='Other'),name='Private')
        self.token, self.raw=create_integration_token(self.space,'paperclip',['tasks:read','tasks:write'],self.owner)
        self.auth={'HTTP_AUTHORIZATION':'Bearer '+self.raw}
    def test_token_permissions_and_idempotent_create(self):
        import json
        url='/api/v1/tasks/'
        payload={'project_id':self.project.pk,'title':'Deploy','reference':{'provider':'paperclip','external_id':'job-123','url':'https://example.com/job'}}
        self.assertEqual(self.client.get(url).status_code,401)
        self.assertEqual(self.client.post(url,data=json.dumps({**payload,'project_id':self.other.pk}),content_type='application/json',**self.auth).status_code,404)
        first=self.client.post(url,data=json.dumps(payload),content_type='application/json',**self.auth)
        self.assertEqual(first.status_code,201)
        second=self.client.post(url,data=json.dumps(payload),content_type='application/json',**self.auth)
        self.assertEqual(second.status_code,200)
        self.assertTrue(second.json()['replayed'])
        self.assertEqual(Task.objects.count(),1)
        task_id=first.json()['item']['id']
        response=self.client.patch(f'/api/v1/tasks/{task_id}/',data=json.dumps({'status':'doing'}),content_type='application/json',**self.auth)
        self.assertEqual(response.status_code,200)
        self.assertEqual(Task.objects.get(pk=task_id).status,'doing')
        self.assertEqual(self.client.get(f'/api/v1/tasks/{self.other.pk + 10000}/',**self.auth).status_code,404)
    def test_read_only_and_revoke(self):
        import json
        from .ecosystem import create_integration_token
        read, raw=create_integration_token(self.space,'tickets',['tasks:read'],self.owner)
        header={'HTTP_AUTHORIZATION':'Bearer '+raw}
        self.assertEqual(self.client.get('/api/v1/tasks/',**header).status_code,200)
        self.assertEqual(self.client.post('/api/v1/tasks/',data=json.dumps({'project_id':self.project.pk,'title':'No'}),content_type='application/json',**header).status_code,401)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.post(f'/spaces/{self.space.pk}/integrations/{read.pk}/revoke/').status_code,302)
        self.assertEqual(self.client.get('/api/v1/tasks/',**header).status_code,401)
    def test_cross_tenant_admin_forbidden(self):
        other_user=get_user_model().objects.create_user('outsider')
        self.client.force_login(other_user)
        self.assertEqual(self.client.get(f'/spaces/{self.space.pk}/integrations/').status_code,404)
        self.assertEqual(self.client.post(f'/spaces/{self.space.pk}/integrations/{self.token.pk}/revoke/').status_code,404)

    def test_pagination_expiry_rate_limit_and_conflict(self):
        import json
        from django.utils import timezone
        from datetime import timedelta
        first=Task.objects.create(project=self.project,title='First',status='todo')
        second=Task.objects.create(project=self.project,title='Second',status='todo')
        Task.objects.create(project=self.other,title='Hidden',status='todo')
        url='/api/v1/tasks/'
        page=self.client.get(url+'?limit=1&status=todo',**self.auth).json()
        self.assertEqual(page['items'][0]['id'],str(first.pk))
        self.assertEqual(self.client.get(url+'?after='+page['next_after'],**self.auth).json()['items'][0]['id'],str(second.pk))
        self.assertEqual(self.client.patch(url+str(first.pk)+'/',data=json.dumps({'status':'done'}),content_type='application/json',HTTP_IF_UNMODIFIED_SINCE_VERSION='stale',**self.auth).status_code,409)
        self.token.refresh_from_db()
        self.token.window_count=120
        self.token.save()
        self.assertEqual(self.client.get(url,**self.auth).status_code,429)
        self.token.expires_at=timezone.now()-timedelta(seconds=1)
        self.token.save()
        self.assertEqual(self.client.get(url,**self.auth).status_code,401)

    def test_agent_documentation_and_human_revision(self):
        import json
        from .ecosystem import create_integration_token
        from .models import KnowledgePage
        _, raw=create_integration_token(self.space,'docs',['knowledge:read','knowledge:write'],self.owner)
        auth={'HTTP_AUTHORIZATION':'Bearer '+raw}
        url=f'/api/v1/projects/{self.project.pk}/pages/'
        response=self.client.post(url,data=json.dumps({'title':'Runbook','body':'Restart safely'}),content_type='application/json',**auth)
        self.assertEqual(response.status_code,201)
        page=KnowledgePage.objects.get()
        detail=url+str(page.pk)+'/'
        self.assertEqual(self.client.patch(detail,data=json.dumps({'version':1,'body':'Verify health'}),content_type='application/json',**auth).status_code,200)
        self.assertEqual(self.client.patch(detail,data=json.dumps({'version':1,'body':'Stale'}),content_type='application/json',**auth).status_code,409)
        self.assertEqual(page.revisions.count(),2)
        self.assertEqual(self.client.get(f'/api/v1/projects/{self.other.pk}/pages/',**auth).status_code,404)
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(f'/projects/{self.project.pk}/knowledge/{page.pk}/'),'Verify health')
        self.assertEqual(self.client.post(f'/projects/{self.project.pk}/knowledge/{page.pk}/edit/',{'title':'Runbook','body':'Human update','version':2}).status_code,302)
        self.assertEqual(page.revisions.count(),3)

    def test_projects_api_lists_creates_and_stays_in_its_workspace(self):
        import json
        from .ecosystem import create_integration_token
        from .models import KnowledgePage
        Task.objects.create(project=self.project,title='Open',status='todo')
        Task.objects.create(project=self.project,title='Closed',status='done')
        KnowledgePage.objects.create(project=self.project,title='One')
        KnowledgePage.objects.create(project=self.project,title='Two')
        url='/api/v1/projects/'
        _, read=create_integration_token(self.space,'reader',['tasks:read'],self.owner)
        _, write=create_integration_token(self.space,'writer',['tasks:read','projects:write'],self.owner)
        header=lambda raw: {'HTTP_AUTHORIZATION':'Bearer '+raw}
        post=lambda raw,body: self.client.post(url,data=json.dumps(body),content_type='application/json',**header(raw))
        items=self.client.get(url,**header(read)).json()['items']
        self.assertEqual([i['id'] for i in items],[str(self.project.pk)])
        self.assertEqual(items[0]['pages'],2)
        self.assertEqual(items[0]['tasks'],{'backlog':0,'todo':1,'doing':0,'done':1})
        self.assertEqual(self.client.get(url).status_code,401)
        self.assertEqual(post(read,{'name':'No'}).status_code,401)
        first=post(write,{'name':' Website '})
        self.assertEqual(first.status_code,201)
        again=post(write,{'name':'Website'})
        self.assertEqual((again.status_code,again.json()['replayed'],again.json()['item']['id']),(200,True,first.json()['item']['id']))
        self.assertEqual(post(write,{'name':''}).status_code,400)
        self.assertEqual(post(write,{'name':'x','space':1}).status_code,400)


class LinkedTaskTests(TestCase):
    def setUp(self):
        from .ecosystem import create_integration_token
        get_user_model().objects.create_user('owner')
        self.space=Space.objects.create(name='Studio')
        self.project=Project.objects.create(space=self.space,name='Site')
        self.tasks=[Task.objects.create(project=self.project,title=t) for t in ('One','Two')]
        self.auth={'HTTP_AUTHORIZATION':'Bearer '+create_integration_token(self.space,'Paperclip',['tasks:read','tasks:write'],None)[1]}
        self.reader={'HTTP_AUTHORIZATION':'Bearer '+create_integration_token(self.space,'Reader',['tasks:read'],None)[1]}
    def link(self,task,external_id='MAD-1',auth=None,provider='paperclip'):
        return self.client.put(f'/api/v1/tasks/{task.pk}/references/{provider}/',data=json.dumps({'external_id':external_id,'url':''}),content_type='application/json',**(auth or self.auth))
    def test_link_replace_and_unlink(self):
        one,two=self.tasks
        before=one.updated
        self.assertEqual(self.link(one).json()['item']['references'],[{'provider':'paperclip','external_id':'MAD-1','url':''}])
        one.refresh_from_db(); self.assertGreater(one.updated,before)
        self.assertEqual(self.link(one).status_code,200)
        self.assertEqual(self.link(two).status_code,409)
        self.assertEqual([r['external_id'] for r in self.link(one,'MAD-2').json()['item']['references']],['MAD-2'])
        self.assertEqual(self.link(two).status_code,200)
        self.assertEqual(self.client.delete(f'/api/v1/tasks/{one.pk}/references/paperclip/',**self.auth).json()['item']['references'],[])
    def test_links_are_checked_and_stay_in_their_workspace(self):
        foreign=Task.objects.create(project=Project.objects.create(space=Space.objects.create(name='Other'),name='X'),title='Private')
        self.assertEqual(self.link(foreign).status_code,404)
        self.assertEqual(self.link(self.tasks[0],auth=self.reader).status_code,401)
        self.assertEqual(self.link(self.tasks[0],provider='other').status_code,404)
        self.assertEqual(self.link(self.tasks[0],'').status_code,400)
    def test_linked_and_changed_filters(self):
        from urllib.parse import quote
        one,two=self.tasks
        self.link(one)
        ids=lambda query: [t['id'] for t in self.client.get('/api/v1/tasks/?'+query,**self.reader).json()['items']]
        self.assertEqual(ids('provider=paperclip'),[str(one.pk)])
        self.assertEqual(ids('provider=paperclip&external_id=MAD-9'),[])
        one.refresh_from_db()
        self.assertEqual(ids('updated_since='+quote(one.updated.isoformat())),[str(one.pk)])
        for bad in ('nope','2026-01-01T00:00:00','2026-99-01T00:00:00Z'):
            self.assertEqual(self.client.get('/api/v1/tasks/?updated_since='+bad,**self.reader).status_code,400,bad)

class HostedSettingsTests(TestCase):
    def load(self,**extra):
        import os, subprocess, sys, json
        env={k:v for k,v in os.environ.items() if not k.startswith(("DB_","PG","VERCEL")) and k not in ("DEBUG","SECRET_KEY","PRODUCTION","ALLOWED_HOSTS")}
        code="import json,app.settings as s;print(json.dumps([s.MISSING_SETTINGS,s.ALLOWED_HOSTS,s.CSRF_TRUSTED_ORIGINS,s.DATABASES['default']['HOST'] if 'HOST' in s.DATABASES['default'] else None,s.SECURE_SSL_REDIRECT,s.SECRET_KEY]))"
        return json.loads(subprocess.run([sys.executable,"-c",code],env={**env,"VERCEL":"1","VERCEL_PROJECT_PRODUCTION_URL":"work.vercel.app",**extra},capture_output=True,text=True,check=True).stdout)
    def test_vercel_configures_itself(self):
        missing,hosts,origins,host,ssl,_=self.load(SECRET_KEY="x"*50,PGHOST="db.neon.tech",PGUSER="u",PGPASSWORD="p",PGDATABASE="d")
        self.assertEqual(missing,[])
        self.assertIn("work.vercel.app",hosts)
        self.assertEqual((origins,host,ssl),(["https://work.vercel.app"],"db.neon.tech",True))
    def test_vercel_needs_only_a_database(self):
        missing,*_,key=self.load()
        self.assertEqual(missing,["a PostgreSQL database"])
        self.assertNotEqual(key,self.load()[-1])
        neon={"PGHOST":"db.neon.tech","PGPASSWORD":"a-long-private-password"}
        missing,*_,key=self.load(**neon)
        self.assertEqual(missing,[])
        self.assertEqual(key,self.load(**neon)[-1])
        self.assertNotEqual(key,self.load(**{**neon,"PGPASSWORD":"another-private-password"})[-1])
        self.assertGreaterEqual(len(key),50)
        self.assertNotIn(neon["PGPASSWORD"],key)
        self.assertEqual(len(self.load(PGHOST="db",PGPASSWORD="short")[0]),1)
    def test_unconfigured_site_serves_only_its_diagnosis(self):
        with self.settings(MISSING_SETTINGS=["a PostgreSQL database"]):
            self.assertRedirects(self.client.get("/api/v1/tasks/"),"/installation/",fetch_redirect_response=False)
            self.assertContains(self.client.get("/installation/"),"a PostgreSQL database",status_code=503)
            self.assertEqual(self.client.get("/health/").status_code,503)


class ConnectTests(TestCase):
    def setUp(self):
        import base64, hashlib
        self.owner=get_user_model().objects.create_user('owner')
        self.space=Space.objects.create(name='Studio')
        self.member=Membership.objects.create(space=self.space,user=self.owner,role='owner')
        self.verifier='v'*50
        self.query={'app':'Paperclip','return_to':'http://localhost:3100/MAD/workstead','state':'s'*30,
            'challenge':base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b'=').decode()}
    def approve(self,**extra):
        from urllib.parse import parse_qs, urlsplit
        self.client.force_login(self.owner)
        url=self.client.post('/connect/',{**self.query,'space':self.space.pk,'decision':'allow',**extra})['Location']
        self.assertTrue(url.startswith(self.query['return_to']+'?'))
        return {k:v[0] for k,v in parse_qs(urlsplit(url).query).items()}
    def redeem(self,code,**extra):
        import json
        return self.client.post('/api/v1/connect/token/',data=json.dumps({'code':code,'verifier':self.verifier,'return_to':self.query['return_to'],**extra}),content_type='application/json')
    def test_connect_use_renew_and_disconnect(self):
        from datetime import timedelta
        from django.utils import timezone
        from .ecosystem import IntegrationToken
        self.assertIn('/login/?next=',self.client.get('/connect/',self.query)['Location'])
        self.client.force_login(self.owner)
        self.assertContains(self.client.get('/connect/',self.query),'localhost:3100')
        back=self.approve()
        self.assertEqual(back['state'],self.query['state'])
        response=self.redeem(back['code'])
        self.assertEqual((response.status_code,response.json()['space']['name']),(201,'Studio'))
        self.assertEqual(self.redeem(back['code']).status_code,400)
        header={'HTTP_AUTHORIZATION':'Bearer '+response.json()['token']}
        IntegrationToken.objects.update(expires_at=timezone.now()+timedelta(days=1))
        self.assertEqual(self.client.get('/api/v1/projects/',**header).status_code,200)
        self.assertGreater(IntegrationToken.objects.get().expires_at,timezone.now()+timedelta(days=89))
        self.assertEqual(self.client.delete('/api/v1/connect/token/',**header).status_code,200)
        self.assertEqual(self.client.get('/api/v1/projects/',**header).status_code,401)
    def test_code_needs_its_verifier_address_time_and_owner(self):
        from django.utils import timezone
        from .connect import ConnectCode
        self.assertEqual(self.redeem(self.approve()['code'],verifier='wrong').status_code,400)
        self.assertEqual(self.redeem(self.approve()['code'],return_to='https://other.example/').status_code,400)
        code=self.approve()['code']
        ConnectCode.objects.update(expires_at=timezone.now())
        self.assertEqual(self.redeem(code).status_code,400)
        code=self.approve()['code']
        self.member.role='viewer'; self.member.save()
        self.assertEqual(self.redeem(code).status_code,400)
        self.assertEqual(self.client.get('/connect/',self.query).status_code,403)
    def test_only_safe_return_addresses_and_own_workspaces(self):
        from .connect import ConnectCode
        self.client.force_login(self.owner)
        for bad in ('http://evil.example/','javascript:alert(1)','https://a@b.example/','https://a.example/?x=1','//evil.example','https://a.example\\@evil.example'):
            self.assertEqual(self.client.get('/connect/',{**self.query,'return_to':bad}).status_code,400,bad)
        other=Space.objects.create(name='Other')
        self.assertEqual(self.client.post('/connect/',{**self.query,'space':other.pk,'decision':'allow'}).status_code,200)
        self.assertFalse(ConnectCode.objects.exists())
        self.assertIn('connect=cancelled',self.client.post('/connect/',{**self.query,'decision':'cancel'})['Location'])
    def test_due_date_uses_a_date_picker_and_keeps_its_value(self):
        from datetime import date
        self.client.force_login(self.owner)
        task=Task.objects.create(project=Project.objects.create(space=self.space,name='Site'),title='Launch',due=date(2027,1,5))
        self.assertContains(self.client.get(f'/projects/{task.project_id}/tasks/{task.pk}/edit/'),'<input type="date" name="due" value="2027-01-05" id="id_due">',html=True)

class PlanningTests(TestCase):
    def test_sprint_lifecycle_and_isolation(self):
        from .models import Sprint
        owner=get_user_model().objects.create_user("planner")
        viewer=get_user_model().objects.create_user("observer")
        space=Space.objects.create(name="Planning")
        Membership.objects.create(space=space,user=owner,role="owner")
        Membership.objects.create(space=space,user=viewer,role="viewer")
        project=Project.objects.create(space=space,name="Pilot")
        other=Project.objects.create(space=Space.objects.create(name="Other"),name="Private")
        task=Task.objects.create(project=project,title="Open")
        done=Task.objects.create(project=project,title="Finished",status="done")
        self.client.force_login(owner)
        base=f"/projects/{project.pk}/planning/"
        data={"name":"Pilot sprint","goal":"Ship","starts":"2027-01-01","ends":"2027-01-14"}
        self.assertEqual(self.client.post(base+"new/",{**data,"ends":"2026-01-01"}).status_code,400)
        self.assertEqual(self.client.post(base+"new/",data).status_code,302)
        sprint=Sprint.objects.get()
        for item in (task,done):
            self.assertEqual(self.client.post(base+f"tasks/{item.pk}/",{"sprint":sprint.pk}).status_code,302)
        self.assertContains(self.client.get(base),"Pilot sprint")
        self.assertEqual(self.client.get(f"/projects/{other.pk}/planning/").status_code,404)
        self.assertEqual(self.client.post(base+f"{sprint.pk}/",{"state":"active"}).status_code,302)
        self.client.force_login(viewer)
        self.assertEqual(self.client.post(base+f"{sprint.pk}/",{"state":"closed"}).status_code,403)
        self.client.force_login(owner)
        self.assertEqual(self.client.post(base+f"{sprint.pk}/",{"state":"closed"}).status_code,302)
        task.refresh_from_db(); done.refresh_from_db()
        self.assertIsNone(task.sprint_id)
        self.assertEqual(done.sprint_id,sprint.pk)

class NamingTests(TestCase):
    TITLE="MallardDesk – Projects, help desk and docs</title>"
    def test_title_says_what_the_app_does(self):
        user=get_user_model().objects.create_user("owner")
        page=self.client.get("/login/")
        self.assertContains(page,"<title>Sign in · "+self.TITLE)
        self.assertContains(page,"Your projects, help desk and docs, in one place.")
        self.assertContains(self.client.post("/login/",{"username":"owner","password":"wrong"}),'role="alert"')
        space=Space.objects.create(name="Operations")
        Membership.objects.create(space=space,user=user,role="owner")
        project=Project.objects.create(space=space,name="Infrastructure")
        self.client.force_login(user)
        self.assertContains(self.client.get(f"/projects/{project.pk}/"),"<title>Infrastructure · "+self.TITLE)

    def test_rename_keeps_a_chosen_site_name(self):
        from importlib import import_module
        from django.apps import apps
        from .models import SiteConfiguration
        rename=import_module("workspace.migrations.0010_rename_to_mallarddesk").rename("Workstead","MallardDesk")
        for before,after in (("Workstead","MallardDesk"),("Customer workspace","Customer workspace")):
            SiteConfiguration.objects.update_or_create(pk=1,defaults={"name":before})
            rename(apps,None)
            self.assertEqual(SiteConfiguration.objects.get(pk=1).name,after)

class TeamTests(TestCase):
    PASSWORD="Strong-invite-987!"
    def setUp(self):
        users=get_user_model().objects
        self.owner,self.admin,self.member,self.outsider=(users.create_user(n) for n in ("owner","admin","member","outsider"))
        self.space=Space.objects.create(name="Operations")
        self.roles={u:Membership.objects.create(space=self.space,user=u,role=u.username) for u in (self.owner,self.admin,self.member)}
        self.base=f"/spaces/{self.space.pk}/"
    def invite(self,by,role="member"):
        self.client.force_login(by)
        response=self.client.post(self.base+"invite/",{"note":"New hire","role":role})
        link=(response.context or {}).get("link")
        self.client.logout()
        return response,link and link.removeprefix("http://testserver")
    def account(self,name="newcomer"):
        return {"username":name,"email":name+"@example.com","password1":self.PASSWORD,"password2":self.PASSWORD}

    def test_a_link_creates_one_account_in_one_workspace(self):
        from .models import Invitation
        response,link=self.invite(self.owner)
        self.assertContains(response,link)
        self.assertEqual(response["Cache-Control"],"no-store")
        self.assertNotIn(link.split("/")[2],str(Invitation.objects.values()))
        self.assertContains(self.client.get(link),"Join Operations")
        self.assertEqual(self.client.post(link,{**self.account(),"password2":"different"}).status_code,200)
        self.assertRedirects(self.client.post(link,self.account()),self.base)
        user=get_user_model().objects.get(username="newcomer")
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertEqual([(m.space,m.role) for m in user.membership_set.all()],[(self.space,"member")])
        self.client.logout()
        self.assertEqual(self.client.get(link).status_code,404)
        self.assertEqual(self.client.post(link,self.account("second")).status_code,404)
        self.assertFalse(get_user_model().objects.filter(username="second").exists())

    def test_an_existing_account_joins_and_keeps_a_role_it_has(self):
        _,link=self.invite(self.owner,"viewer")
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.get(link),self.base)
        self.assertEqual(Membership.objects.get(pk=self.roles[self.admin].pk).role,"admin")
        self.client.force_login(self.outsider)
        self.assertContains(self.client.get(link),"Join as outsider")
        self.client.post(link)
        self.assertEqual(Membership.objects.get(user=self.outsider).role,"viewer")

    def test_links_end_with_time_cancelling_and_the_inviters_rights(self):
        from django.utils import timezone
        from .models import Invitation
        self.assertEqual(self.invite(self.member)[0].status_code,403)
        self.assertIsNone(self.invite(self.admin,"admin")[1])
        self.assertFalse(Invitation.objects.exists())
        _,link=self.invite(self.admin)
        Membership.objects.filter(user=self.admin).update(role="member")
        self.assertEqual(self.client.get(link).status_code,404)
        Membership.objects.filter(user=self.admin).update(role="admin")
        self.assertEqual(self.client.get(link).status_code,200)
        Invitation.objects.update(expires_at=timezone.now())
        self.assertEqual(self.client.get(link).status_code,404)
        _,link=self.invite(self.owner,"admin")
        cancel=self.base+f"invite/{Invitation.objects.get(role='admin').pk}/cancel/"
        for user,status in ((self.outsider,404),(self.member,403),(self.admin,403),(self.owner,302)):
            self.client.force_login(user)
            self.assertEqual(self.client.post(cancel).status_code,status)
        self.client.logout()
        self.assertEqual(self.client.get(link).status_code,404)

    def test_roles_cannot_be_escalated(self):
        def change(by,target,role):
            self.client.force_login(by)
            return self.client.post(self.base+f"members/{self.roles[target].pk}/role/",{"role":role}).status_code
        for by,target,role,status in ((self.outsider,self.member,"viewer",404),(self.member,self.member,"admin",403),(self.admin,self.member,"admin",403),(self.admin,self.admin,"viewer",403),
                                      (self.admin,self.owner,"viewer",403),(self.owner,self.owner,"viewer",403),(self.owner,self.member,"owner",403),(self.admin,self.member,"viewer",302),(self.owner,self.member,"admin",302)):
            self.assertEqual(change(by,target,role),status,(by.username,target.username,role))
        self.assertEqual(Membership.objects.get(user=self.member).role,"admin")

    def test_people_can_leave_but_an_owner_cannot(self):
        for user,status in ((self.member,302),(self.owner,403)):
            self.client.force_login(user)
            self.assertEqual(self.client.post(self.base+f"members/{self.roles[user].pk}/remove/").status_code,status)
        self.assertEqual(Membership.objects.filter(space=self.space).count(),2)

class ArchiveTests(TestCase):
    def setUp(self):
        self.owner,self.member=(get_user_model().objects.create_user(n) for n in ("owner","member"))
        self.space=Space.objects.create(name="Operations")
        for user in (self.owner,self.member): Membership.objects.create(space=self.space,user=user,role=user.username)
        self.project=Project.objects.create(space=self.space,name="Infrastructure")
        self.task=Task.objects.create(project=self.project,title="Patch servers",status="todo")
        self.base=f"/projects/{self.project.pk}/"
        self.client.force_login(self.owner)

    def test_rename(self):
        self.assertRedirects(self.client.post(self.base+"settings/",{"name":"Platform"}),self.base+"settings/")
        self.assertRedirects(self.client.post(f"/spaces/{self.space.pk}/settings/",{"name":"Ops"}),f"/spaces/{self.space.pk}/settings/")
        self.assertContains(self.client.get("/"),"Platform")
        self.client.force_login(self.member)
        for url in (self.base+"settings/",f"/spaces/{self.space.pk}/settings/"): self.assertEqual(self.client.post(url,{"name":"No"}).status_code,403)
        for url in (self.base+"archive/",f"/spaces/{self.space.pk}/archive/"): self.assertEqual(self.client.post(url,{"archive":"1"}).status_code,403)
        self.client.force_login(get_user_model().objects.create_user("outsider"))
        for url in (self.base+"settings/",self.base+"archive/",f"/spaces/{self.space.pk}/settings/",f"/spaces/{self.space.pk}/archive/"): self.assertEqual(self.client.post(url,{"archive":"1","name":"No"}).status_code,404)

    def test_archived_project_is_read_only_and_comes_back(self):
        self.client.post(self.base+"archive/",{"archive":"1"})
        self.assertNotContains(self.client.get("/"),"Infrastructure")
        self.assertContains(self.client.get(f"/spaces/{self.space.pk}/"),"Archived projects")
        page=self.client.get(self.base)
        self.assertContains(page,"Patch servers")
        self.assertContains(page,"can be read but not changed")
        for url,data in ((self.base+"new/",{"title":"No"}),(self.base+f"tasks/{self.task.pk}/",{"title":"No"}),(self.base+f"tasks/{self.task.pk}/move/",{"status":"done"}),(self.base+"knowledge/new/",{"title":"No"}),(self.base+"planning/new/",{})):
            self.assertEqual(self.client.post(url,data).status_code,403,url)
        self.client.post(self.base+"archive/",{"archive":"0"})
        self.assertEqual(self.client.post(self.base+f"tasks/{self.task.pk}/move/",{"status":"done"}).status_code,302)

    def test_archived_workspace_takes_no_new_work(self):
        url=f"/spaces/{self.space.pk}/"
        self.client.post(url+"archive/",{"archive":"1"})
        self.assertContains(self.client.get("/"),"Archived workspaces")
        self.assertEqual(self.client.get(self.base).status_code,200)
        for path in ("projects/new/","members/add/","invite/"): self.assertEqual(self.client.post(url+path,{"name":"No"}).status_code,403,path)
        self.assertEqual(self.client.post(self.base+f"tasks/{self.task.pk}/move/",{"status":"done"}).status_code,403)
        self.client.post(url+"archive/",{"archive":"0"})
        self.assertContains(self.client.get("/"),"Infrastructure")

    def test_api_leaves_archived_projects_out_but_keeps_linked_tasks_in_step(self):
        from .ecosystem import create_integration_token
        _,raw=create_integration_token(self.space,"Paperclip",("tasks:read","tasks:write","projects:write","knowledge:write"),self.owner)
        auth={"HTTP_AUTHORIZATION":"Bearer "+raw}
        post=lambda path,body:self.client.post("/api/v1/"+path,json.dumps(body),content_type="application/json",**auth)
        self.client.post(self.base+"archive/",{"archive":"1"})
        self.assertEqual(self.client.get("/api/v1/projects/",**auth).json()["items"],[])
        for path,body in (("tasks/",{"project_id":self.project.pk,"title":"No"}),(f"projects/{self.project.pk}/pages/",{"title":"No","body":""})):
            response=post(path,body)
            self.assertEqual(response.status_code,403)
            self.assertIn("archived",response.json()["error"])
        self.assertEqual(self.client.patch(f"/api/v1/tasks/{self.task.pk}/",json.dumps({"status":"done"}),content_type="application/json",**auth).status_code,200)
        self.assertEqual(post("projects/",{"name":"Infrastructure"}).status_code,201)

class FindTests(TestCase):
    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import KnowledgePage
        self.user,self.mate=(get_user_model().objects.create_user(n) for n in ("finder","mate"))
        self.space,other=Space.objects.create(name="Operations"),Space.objects.create(name="Rival backup")
        for user in (self.user,self.mate): Membership.objects.create(space=self.space,user=user,role="member")
        self.project=Project.objects.create(space=self.space,name="Infrastructure")
        private=Project.objects.create(space=other,name="Secret backup")
        today=timezone.localdate()
        make=lambda title,**more:Task.objects.create(project=self.project,title=title,**{"status":"todo",**more})
        self.mine=make("Mine",assignee=self.user,labels="ops, on-call",priority="high",due=today-timedelta(days=1))
        self.theirs=make("Theirs",assignee=self.mate,labels="ops-team",due=today+timedelta(days=3))
        self.loose=make("Loose",description="weekly backup")
        Task.objects.create(project=private,title="Rival backup job")
        for project in (self.project,private): KnowledgePage.objects.create(project=project,title=f"{project.name} notes",body="backup steps")
        self.client.force_login(self.user)
    def titles(self,query):
        page=self.client.get(f"/projects/{self.project.pk}/?{query}")
        self.assertEqual(page.status_code,200)
        return [t.title for t in page.context["items"]]

    def test_filters(self):
        for query,expected in (("assignee=me",["Mine"]),("assignee=none",["Loose"]),(f"assignee={self.mate.pk}",["Theirs"]),("label=ops",["Mine"]),("label=on-call",["Mine"]),("priority=high",["Mine"]),("due=late",["Mine"]),("due=week",["Theirs"]),
                               ("label=ops&assignee=none",[]),("assignee=zzz&priority=zzz&due=zzz",["Mine","Theirs","Loose"]),("assignee="+"9"*30,["Mine","Theirs","Loose"])):
            self.assertEqual(self.titles(query),expected,query)

    def test_moving_keeps_the_filters_and_stays_on_this_site(self):
        url=f"/projects/{self.project.pk}/tasks/{self.mine.pk}/move/"
        self.assertRedirects(self.client.post(url,{"status":"doing","kept":"assignee=me&q=a b"}),f"/projects/{self.project.pk}/?assignee=me&q=a+b")
        self.assertTrue(self.client.post(url,{"status":"doing","kept":"//evil.example/\r\nX: y"}).url.startswith(f"/projects/{self.project.pk}/?"))
        self.assertEqual([e.action for e in self.mine.events.all()],["Moved from To do to In progress"])

    def test_search_finds_only_what_you_can_open(self):
        find=lambda q:[(i["kind"],i["title"]) for i in self.client.get("/search/",{"q":q,"format":"json"}).json()["items"]]
        self.assertEqual(find("backup"),[("Task","Loose"),("Page","Infrastructure notes")])
        self.assertEqual(find(f"#{self.mine.number}"),[("Task","Mine")])
        self.assertEqual(find(""),[("Project","Infrastructure")])
        self.assertContains(self.client.get("/search/?q=<script>"),"&lt;script&gt;")
        self.client.logout()
        self.assertEqual(self.client.get("/search/?q=backup").status_code,302)

class AccountTests(TestCase):
    def test_details_and_password(self):
        user=get_user_model().objects.create_user("greg",password="Old-password-123!")
        self.client.force_login(user)
        self.client.post("/account/",{"first_name":"Greg","email":"greg@example.com"})
        user.refresh_from_db()
        # A new password can be sent there, so an open screen alone must not be enough.
        self.assertEqual((user.first_name,user.email),("",""))
        self.client.post("/account/",{"first_name":"Greg","email":"greg@example.com","current":"Old-password-123!","username":"root","is_superuser":"on"})
        user.refresh_from_db()
        self.assertEqual((user.username,user.first_name,user.email,user.is_superuser),("greg","Greg","greg@example.com",False))
        new={"form":"password","new_password1":"New-password-456!","new_password2":"New-password-456!"}
        self.assertEqual(self.client.post("/account/",{**new,"old_password":"wrong"}).status_code,200)
        self.assertRedirects(self.client.post("/account/",{**new,"old_password":"Old-password-123!"}),"/account/")
        user.refresh_from_db()
        self.assertTrue(user.check_password("New-password-456!"))

    def test_times_follow_the_site_timezone(self):
        from datetime import datetime, timezone as tz
        from unittest.mock import patch
        from .models import SiteConfiguration
        user=get_user_model().objects.create_user("greg")
        space=Space.objects.create(name="Operations")
        Membership.objects.create(space=space,user=user,role="owner")
        Task.objects.create(project=Project.objects.create(space=space,name="P"),title="Due tomorrow",due="2027-03-02")
        config,_=SiteConfiguration.objects.get_or_create(pk=1)
        with patch("django.utils.timezone.now",return_value=datetime(2027,3,2,2,tzinfo=tz.utc)):
            self.client.force_login(user)
            for name,due in (("UTC",1),("America/New_York",0),("Not/A_Zone",1)):
                SiteConfiguration.objects.filter(pk=config.pk).update(timezone=name)
                self.assertEqual(self.client.get("/").context["due_count"],due,name)

class KnowledgeBase(TestCase):
    def setUp(self):
        from .models import KnowledgePage
        self.user,self.viewer,self.outsider=(get_user_model().objects.create_user(n) for n in ("writer","viewer","outsider"))
        self.space=Space.objects.create(name="Operations")
        other=Space.objects.create(name="Rival")
        for space,user,role in ((self.space,self.user,"member"),(self.space,self.viewer,"viewer"),(other,self.outsider,"owner")): Membership.objects.create(space=space,user=user,role=role)
        self.project=Project.objects.create(space=self.space,name="Infrastructure")
        self.sibling=Project.objects.create(space=self.space,name="Website")
        self.task=Task.objects.create(project=self.project,title="Rotate <keys>")
        self.foreign=Task.objects.create(project=self.sibling,title="Hidden elsewhere")
        self.foreign_page=KnowledgePage.objects.create(project=self.sibling,title="Style guide")
        self.base=f"/projects/{self.project.pk}/knowledge/"
        self.client.force_login(self.user)
    def make(self,title,body="",parent=""):
        from .models import KnowledgePage
        response=self.client.post(self.base+"new/",{"title":title,"body":body,"parent":parent})
        self.assertEqual(response.status_code,302,response.content[-900:])
        return KnowledgePage.objects.latest("pk")
    def save(self,page,**changes):
        page.refresh_from_db()
        return self.client.post(f"{self.base}{page.pk}/edit/",{"title":page.title,"body":page.body,"parent":page.parent_id or "","version":page.version,**changes})
    def html(self,body,write=False,**more):
        from .markup import render
        return render(body,self.project,write,**more)

class KnowledgeTests(KnowledgeBase):
    def test_markdown_is_rendered_and_cannot_carry_code(self):
        html=self.html("# Top\n\n**bold** and `x`\n\n| a | b |\n| - | - |\n| 1 | 2 |\n\n- [x] done\n\n```sh\nls <dir>\n```\nhttps://example.com notes.md")
        for part in ("<h3>Top</h3>","<strong>bold</strong>","<td>1</td>",'type="checkbox"',"ls &lt;dir&gt;",'<a href="https://example.com" rel="nofollow noopener">'): self.assertIn(part,html)
        self.assertNotIn('href="http://notes.md"',html)
        for body in ("<script>alert(1)</script>","<img src=x onerror=alert(1)>","[x](javascript:alert(1))","[x](JaVaScRiPt:alert(1))","[x](data:text/html,<script>)","![x](javascript:alert(1))","<javascript:alert(1)>","[[<script>alert(1)</script>]]",'[x](https://a "\\" onmouseover=alert(1)")',"```\"><script>\nx\n```","- [ ] <script>","[a]: javascript:alert(1)\n\n[a]"):
            for write in (True,False):
                out=self.html(body,write).lower()
                for bad in ("<script",'<img src=x','href="javascript','src="javascript','href="data:text'): self.assertNotIn(bad,out,body)
        self.assertEqual(self.html("# Runbook\n\nText",title="runbook"),"<p>Text</p>\n")

    def test_references_link_only_inside_the_project(self):
        page=self.make("Key policy")
        html=self.html(f"See #{self.task.number}, [[key POLICY]], `#{self.task.number}` and {self.foreign.label}x and [[Style guide]] and #999999999999999999")
        self.assertEqual(html.count("<a "),2)
        self.assertIn(f'<a href="/projects/{self.project.pk}/tasks/{self.task.pk}/" title="Rotate &lt;keys&gt;">#{self.task.number}</a>',html)
        self.assertIn(f'<a href="{self.base}{page.pk}/">key POLICY</a>',html)
        self.assertNotIn("Hidden elsewhere",html)
        self.assertIn(f'class="missing" href="{self.base}new/?title=A+%26+b"',self.html("[[A & b]]",True))
        self.assertContains(self.client.get(self.base+"new/?title=A+%26+b"),'value="A &amp; b"')

    def test_renaming_keeps_links_and_backlinks(self):
        page=self.make("Key policy")
        source=self.make("Runbook",f"Read [[Key policy]] for #{self.task.number}")
        self.assertEqual(self.save(page,title="Secrets policy").status_code,302)
        self.assertContains(self.client.get(f"{self.base}{source.pk}/"),f'<a href="{self.base}{page.pk}/">Key policy</a>')
        self.assertEqual(self.client.get(f"{self.base}{page.pk}/").context["backlinks"],[source])
        self.assertEqual(self.client.get(f"/projects/{self.project.pk}/tasks/{self.task.pk}/").context["mentions"],[source])
        # A new page that takes the old title takes the links too.
        self.make("Key policy")
        self.assertEqual(self.client.get(f"{self.base}{page.pk}/").context["backlinks"],[])

    def test_tree_moves_and_refuses_loops_and_other_projects(self):
        top=self.make("Runbooks")
        middle=self.make("Backups",parent=top.pk)
        leaf=self.make("Restore drill",parent=middle.pk)
        rows=self.client.get(self.base).context["rows"]
        self.assertEqual([(p.title,d) for p,d,_ in rows],[("Runbooks",0),("Backups",1),("Restore drill",2)])
        page=self.client.get(f"{self.base}{leaf.pk}/")
        self.assertEqual([p.title for p in page.context["path"]],["Runbooks","Backups"])
        self.assertContains(page,'aria-current="page">Restore drill</a>')
        for bad in (top.pk,middle.pk,leaf.pk,self.foreign_page.pk,"x"):
            self.assertEqual(self.save(top,parent=bad).status_code,200,bad)
        self.assertEqual(self.save(leaf,parent=top.pk).status_code,302)
        leaf.refresh_from_db()
        # Moving a page is not a new version of its words.
        self.assertEqual((leaf.parent_id,leaf.version,leaf.revisions.count()),(top.pk,1,1))

    def test_archiving_takes_the_pages_below_and_brings_back_the_same_ones(self):
        top=self.make("Runbooks")
        middle=self.make("Backups","tape",parent=top.pk)
        leaf=self.make("Restore drill",parent=middle.pk)
        send=lambda page,value:self.client.post(f"{self.base}{page.pk}/archive/",{"archive":value})
        listed=lambda:[p.title for p,_,_ in self.client.get(self.base).context["rows"]]
        send(leaf,"1")
        send(top,"1")
        self.assertEqual(listed(),[])
        self.assertEqual(self.client.get("/search/?q=tape&format=json").json()["items"],[])
        self.assertContains(self.client.get(f"{self.base}{middle.pk}/"),"This page is archived")
        self.assertEqual(self.save(middle,body="No").status_code,403)
        self.assertEqual(self.client.post(self.base+"links/",{"page":middle.pk,"task":self.task.pk}).status_code,404)
        send(top,"0")
        self.assertEqual(listed(),["Runbooks","Backups"])
        send(top,"1")
        send(leaf,"0")
        self.assertEqual(listed(),["Restore drill"])

    def test_restore_adds_a_version_and_keeps_every_other(self):
        page=self.make("Runbook","one\ntwo")
        self.save(page,title="Playbook",body="one\nthree")
        url=f"{self.base}{page.pk}/versions/1/"
        view=self.client.get(url)
        self.assertContains(view,"</span>two</del>")
        self.assertContains(view,"</span>three</ins>")
        self.client.post(url,{"version":1})
        page.refresh_from_db()
        self.assertEqual(page.version,2)
        self.assertRedirects(self.client.post(url,{"version":2}),f"{self.base}{page.pk}/")
        page.refresh_from_db()
        self.assertEqual((page.title,page.body,page.version),("Runbook","one\ntwo",3))
        self.assertEqual(list(page.revisions.order_by("version").values_list("body","note")),[("one\ntwo",""),("one\nthree",""),("one\ntwo","Restored version 1")])

    def test_a_stale_save_is_refused_twice(self):
        page=self.make("Runbook","one")
        self.save(page,body="two")
        stale=self.client.post(f"{self.base}{page.pk}/edit/",{"title":"Runbook","body":"mine","version":1})
        self.assertEqual(stale.status_code,409)
        self.assertContains(stale,'name="version" value="1"',status_code=409)
        self.assertContains(stale,"mine",status_code=409)

    def test_tasks_and_pages_link_both_ways(self):
        page=self.make("Runbook")
        send=lambda **data:self.client.post(self.base+"links/",{"page":page.pk,"task":self.task.pk,**data})
        self.assertRedirects(send(),f"{self.base}{page.pk}/")
        send()
        self.assertEqual(self.client.get(f"/projects/{self.project.pk}/tasks/{self.task.pk}/").context["linked_pages"],[page])
        self.assertContains(self.client.get(f"{self.base}{page.pk}/"),"Unlink Rotate &lt;keys&gt;")
        self.assertRedirects(send(remove="1",back="task"),f"/projects/{self.project.pk}/tasks/{self.task.pk}/")
        self.assertEqual(page.tasks.count(),0)
        self.assertEqual([e.action for e in self.task.events.order_by("pk")],["Linked page “Runbook”","Unlinked page “Runbook”"])
        for data in ({"task":self.foreign.pk},{"page":self.foreign_page.pk},{"task":"x"},{"task":"9"*30}): self.assertEqual(send(**data).status_code,404,data)

    def test_only_members_read_and_only_writers_change(self):
        page=self.make("Runbook","secret words")
        self.save(page,body="newer words")
        reads=("",f"{page.pk}/",f"{page.pk}/?format=md",f"{page.pk}/versions/1/")
        writes=("new/",f"{page.pk}/edit/",f"{page.pk}/archive/",f"{page.pk}/versions/1/","preview/","links/")
        data={"title":"No","body":"No","version":2,"archive":"1","page":page.pk,"task":self.task.pk}
        for user,read,write in ((self.viewer,200,403),(self.outsider,404,404)):
            self.client.force_login(user)
            for url in reads: self.assertEqual(self.client.get(self.base+url).status_code,read,url)
            for url in writes: self.assertEqual(self.client.post(self.base+url,data).status_code,write,url)
            self.assertEqual(self.client.get(f"{self.base}{page.pk}/edit/").status_code,write)
        self.client.force_login(self.viewer)
        for url in (f"{self.base}{page.pk}/",f"{self.base}{page.pk}/versions/1/",f"/projects/{self.project.pk}/tasks/{self.task.pk}/"):
            self.assertNotContains(self.client.get(url),'method="post" action="/projects/')
        # Another project's address does not open this project's page.
        self.assertEqual(self.client.get(f"/projects/{self.sibling.pk}/knowledge/{page.pk}/").status_code,404)
        self.client.logout()
        for url in reads: self.assertEqual(self.client.get(self.base+url).status_code,302)
        page.refresh_from_db()
        self.assertEqual((page.version,page.archived,page.tasks.count()),(2,None,0))

    def test_download(self):
        page=self.make("Größe / Plan","# Hi\n<b>")
        response=self.client.get(f"{self.base}{page.pk}/?format=md")
        self.assertEqual(response.content.decode(),"# Hi\n<b>")
        self.assertEqual(response["Content-Disposition"],'attachment; filename="groe-plan.md"')
        self.assertEqual(response["X-Content-Type-Options"],"nosniff")

    def test_api_places_and_links_pages(self):
        from .ecosystem import create_integration_token
        from django.utils import timezone
        _,raw=create_integration_token(self.space,"docs",["knowledge:read","knowledge:write","tasks:read"],self.user)
        url=f"/api/v1/projects/{self.project.pk}/pages/"
        def send(method,path="",**data):
            return getattr(self.client,method)(url+path,data=json.dumps(data),content_type="application/json",HTTP_AUTHORIZATION="Bearer "+raw)
        top=send("post",title="Runbooks").json()["item"]
        self.assertEqual((top["parent_id"],top["task_ids"],top["archived"]),(None,[],False))
        leaf=send("post",title="Backups",parent_id=top["id"],task_ids=[self.task.pk]).json()["item"]
        self.assertEqual((leaf["parent_id"],leaf["task_ids"]),(top["id"],[str(self.task.pk)]))
        for data in ({"parent_id":leaf["id"]},{"parent_id":top["id"]},{"parent_id":self.foreign_page.pk},{"parent_id":True},{"parent_id":"x"},{"task_ids":[self.foreign.pk]},{"task_ids":"1"},{"task_ids":[None]},{"body":"\x00"}):
            self.assertEqual(send("patch",top["id"]+"/",version=1,**data).status_code,400,data)
        moved=send("patch",leaf["id"]+"/",version=1,parent_id=None,task_ids=[]).json()["item"]
        self.assertEqual((moved["parent_id"],moved["task_ids"],moved["version"]),(None,[],1))
        self.project.pages.filter(pk=leaf["id"]).update(archived=timezone.now())
        self.assertEqual(send("patch",leaf["id"]+"/",version=1,title="No").status_code,403)
        auth={"HTTP_AUTHORIZATION":"Bearer "+raw}
        self.assertEqual([p["id"] for p in self.client.get(url,**auth).json()["items"]],[top["id"]])
        self.assertTrue(self.client.get(url+leaf["id"]+"/",**auth).json()["item"]["archived"])
        self.assertEqual(self.client.get("/api/v1/projects/",**auth).json()["items"][0]["pages"],1)

class ExpiredFormTests(TestCase):
    def setUp(self):
        from django.test import Client
        self.user=get_user_model().objects.create_superuser("greg","","Strong-setup-987!")
        self.space=Space.objects.create(name="Operations")
        Membership.objects.create(space=self.space,user=self.user,role="owner")
        self.browser=Client(enforce_csrf_checks=True)
    def token(self,url="/login/"):
        import re
        return re.search(r'csrfmiddlewaretoken" value="(\w+)"',self.browser.get(url).content.decode()).group(1)
    def sign_in(self,token,**more): return self.browser.post("/login/",{"username":"greg","password":"Strong-setup-987!","csrfmiddlewaretoken":token,**more})
    def test_a_second_sign_in_form_lands_signed_in(self):
        first,second=self.token(),self.token()
        self.assertRedirects(self.sign_in(first),"/")
        response=self.sign_in(second,next="/account/")
        self.assertRedirects(response,"/login/?next=%2Faccount%2F",fetch_redirect_response=False)
        self.assertRedirects(self.browser.get(response.url),"/account/")
        # An outside address is dropped.
        self.assertRedirects(self.browser.get(self.sign_in(second,next="https://evil.example/").url),"/")
    def test_a_stale_sign_in_never_signs_in_by_itself(self):
        self.token()
        response=self.sign_in("a"*64)
        self.assertContains(self.browser.get(response.url),"Please sign in again")
        self.assertNotIn("_auth_user_id",self.browser.session)
    def test_without_the_cookie_there_is_an_explanation_and_no_loop(self):
        response=self.sign_in("a"*64)
        self.assertContains(response,"blocked a cookie",status_code=403)
    def test_other_stale_forms_change_nothing(self):
        self.sign_in(self.token())
        stale=self.token("/account/")
        self.browser.cookies["csrftoken"]="b"*32
        response=self.browser.post(f"/spaces/{self.space.pk}/settings/",{"name":"Changed","csrfmiddlewaretoken":stale})
        self.assertContains(response,"This page was out of date",status_code=403)
        self.space.refresh_from_db()
        self.assertEqual(self.space.name,"Operations")

PNG=b"\x89PNG\r\n\x1a\n"+b"0"*40

class DraftFileTemplateTests(KnowledgeBase):
    def upload(self,name="plan.png",data=PNG,page="",**more):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return self.client.post(self.base+"files/?format=json",{"file":SimpleUploadedFile(name,data),"page":page,**more})

    def test_a_draft_is_private_and_changes_nothing_until_published(self):
        page=self.make("Runbook","one")
        self.assertRedirects(self.save(page,body="two secret",save_draft="1"),f"{self.base}{page.pk}/edit/")
        page.refresh_from_db()
        self.assertEqual((page.body,page.version),("one",1))
        self.assertContains(self.client.get(f"{self.base}{page.pk}/edit/"),"two secret")
        self.assertContains(self.client.get(f"{self.base}{page.pk}/"),"unpublished draft")
        self.save(page,body="three secret",save_draft="1")
        draft=self.project.drafts.get()
        colleague=get_user_model().objects.create_user("colleague")
        Membership.objects.create(space=self.space,user=colleague,role="member")
        self.client.force_login(colleague)
        for url in ("",f"{page.pk}/",f"{page.pk}/edit/",f"new/?draft={draft.pk}"): self.assertNotContains(self.client.get(self.base+url),"secret")
        self.assertNotContains(self.client.get(self.base),"Your drafts")
        self.assertEqual(self.client.post(f"{self.base}drafts/{draft.pk}/discard/").status_code,404)
        self.client.force_login(self.user)
        self.assertEqual(self.save(page,body="three secret").status_code,302)
        page.refresh_from_db()
        self.assertEqual((page.body,page.version,self.project.drafts.count()),("three secret",2,0))

    def test_new_page_drafts(self):
        send=lambda **data:self.client.post(self.base+"new/",{"title":"Idea","body":"a","parent":"","version":1,**data})
        first=send(save_draft="1").url
        send(title="Other",save_draft="1")
        draft=self.project.drafts.get(title="Idea")
        self.assertTrue(first.endswith(f"?draft={draft.pk}"))
        send(body="b",save_draft="1",draft_id=draft.pk)
        self.assertEqual(self.project.drafts.count(),2)
        self.assertContains(self.client.get(first),f'name="draft_id" value="{draft.pk}"')
        self.assertEqual(self.project.pages.count(),0)
        send(body="c",draft_id=draft.pk)
        self.assertEqual(list(self.project.pages.values_list("title","body")),[("Idea","c")])
        self.assertEqual([d.title for d in self.project.drafts.all()],["Other"])
        self.assertRedirects(self.client.post(f"{self.base}drafts/{self.project.drafts.get().pk}/discard/"),self.base)

    def test_an_older_draft_needs_a_choice_to_replace_a_newer_version(self):
        page=self.make("Runbook","one")
        self.save(page,body="mine",save_draft="1")
        self.project.drafts.update(version=1)
        from .models import KnowledgePage
        from .knowledge import store
        page=KnowledgePage.objects.get(pk=page.pk); page.body="theirs"; store(page,"colleague")
        url=f"{self.base}{page.pk}/edit/"
        self.assertContains(self.client.get(url),'name="version" value="1"')
        data={"title":"Runbook","body":"mine","parent":"","version":1}
        refused=self.client.post(url,data)
        self.assertContains(refused,'name="replace" value="2"',status_code=409)
        store_again=KnowledgePage.objects.get(pk=page.pk); store_again.body="third"; store(store_again,"colleague")
        self.assertEqual(self.client.post(url,{**data,"replace":"2"}).status_code,409)
        self.assertEqual(self.client.post(url,{**data,"replace":"3"}).status_code,302)
        self.assertEqual(list(page.revisions.order_by("version").values_list("body",flat=True)),["one","theirs","third","mine"])

    def test_files_open_safely_and_only_for_members(self):
        page=self.make("Runbook")
        added=self.upload(page=page.pk).json()
        self.assertTrue(added["image"])
        shown=self.client.get(added["url"])
        self.assertEqual((shown.content,shown["Content-Type"],shown["X-Content-Type-Options"]),(PNG,"image/png","nosniff"))
        self.assertIn("private",shown["Cache-Control"])
        # Names and claimed types are not believed.
        for name,data in (("x.png",b"<script>alert(1)</script>"),("x.svg",b"<svg onload='alert(1)'/>"),("x.html",b"<h1>")):
            got=self.client.get(self.upload(name,data,page.pk).json()["url"])
            self.assertEqual(got["Content-Type"],"application/octet-stream")
            self.assertTrue(got["Content-Disposition"].startswith("attachment"))
            self.assertIn("sandbox",got["Content-Security-Policy"])
        self.assertContains(self.client.get(f"{self.base}{page.pk}/"),"x.svg")
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(added["url"]).status_code,200)
        self.assertEqual(self.upload(page=page.pk).status_code,403)
        self.assertEqual(self.client.post(added["url"]+"delete/").status_code,403)
        self.client.force_login(self.outsider)
        for response in (self.client.get(added["url"]),self.upload(page=page.pk),self.client.post(added["url"]+"delete/")): self.assertEqual(response.status_code,404)
        self.client.logout()
        self.assertEqual(self.client.get(added["url"]).status_code,302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(added["url"].replace(self.base,f"/projects/{self.sibling.pk}/knowledge/")).status_code,404)
        self.assertRedirects(self.client.post(added["url"]+"delete/"),f"{self.base}{page.pk}/")
        self.assertEqual(self.client.get(added["url"]).status_code,404)

    def test_file_limits(self):
        from unittest.mock import patch
        page=self.make("Runbook")
        for data in (b"",b"x"*(4*1024*1024+1)): self.assertEqual(self.upload(data=data,page=page.pk).status_code,400)
        self.assertEqual(self.upload(page=self.foreign_page.pk).status_code,404)
        self.upload(page=page.pk)
        with patch("workspace.files.SPACE_LIMIT",60): self.assertIn("200 MB",self.upload(page=page.pk).json()["error"])
        self.client.post(f"{self.base}{page.pk}/archive/",{"archive":"1"})
        self.assertEqual(self.upload(page=page.pk).status_code,404)
        self.assertEqual(self.client.post(f"{self.base}files/{page.files.get().pk}/delete/").status_code,403)

    def test_files_of_an_unpublished_page(self):
        from django.utils import timezone
        from datetime import timedelta
        kept,loose=self.upload().json()["url"],self.upload("loose.png").json()["url"]
        body=f"![plan]({kept})"
        self.client.post(self.base+"new/",{"title":"Idea","body":body,"parent":"","save_draft":"1"})
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(kept).status_code,404)
        self.client.force_login(self.user)
        self.project.files.update(created=timezone.now()-timedelta(days=2))
        self.upload("new.png")
        self.assertEqual([self.client.get(u).status_code for u in (kept,loose)],[200,404])
        self.client.post(self.base+"new/",{"title":"Idea","body":body,"parent":"","draft_id":self.project.drafts.get().pk})
        page=self.project.pages.get()
        self.assertEqual([f.name for f in page.files.all()],["plan.png"])
        self.assertContains(self.client.get(f"{self.base}{page.pk}/"),f'<img src="{kept}" alt="plan"')

    def test_templates_reach_the_workspace_and_no_further(self):
        page=self.make("Release steps","- [ ] tag it")
        url=f"{self.base}{page.pk}/template/"
        self.client.post(url,{"template":"1"})
        self.assertContains(self.client.get(self.base+"new/?template=runbook"),"## Before you start")
        there=f"/projects/{self.sibling.pk}/knowledge/new/?template={page.pk}"
        self.assertContains(self.client.get(there),"- [ ] tag it")
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(url,{"template":"0"}).status_code,403)
        self.client.force_login(self.outsider)
        theirs=Project.objects.create(space=Space.objects.get(name="Rival"),name="Theirs")
        self.assertNotContains(self.client.get(f"/projects/{theirs.pk}/knowledge/new/?template={page.pk}"),"tag it")
        self.client.force_login(self.user)
        self.client.post(url,{"template":"0"})
        self.assertNotContains(self.client.get(there),"tag it")

    def test_diagrams_are_escaped(self):
        html=self.html("```mermaid\nA --> B<script>\n```")
        self.assertIn('<div class="diagram"><pre><code class="language-mermaid">A --&gt; B&lt;script&gt;',html)
        self.assertNotIn("diagram",self.html("```sh\nls\n```"))

class WorkItemBase(TestCase):
    def setUp(self):
        self.user,self.mate,self.viewer,self.outsider=(get_user_model().objects.create_user(n) for n in ("greg","sam","viewer","outsider"))
        self.space=Space.objects.create(name="Mad Mallard")
        for user,role in ((self.user,"owner"),(self.mate,"member"),(self.viewer,"viewer")): Membership.objects.create(space=self.space,user=user,role=role)
        self.rival=Space.objects.create(name="Rival")
        Membership.objects.create(space=self.rival,user=self.outsider,role="owner")
        self.project=Project.objects.create(space=self.space,name="Mallard Desk")
        self.base=f"/projects/{self.project.pk}/"
        self.client.force_login(self.user)
    def item(self,title="Item",**more): return Task.objects.create(project=self.project,title=title,**more)
    def url(self,task,part=""): return f"/projects/{task.project_id}/tasks/{task.pk}/{part}"

class WorkItemTests(WorkItemBase):
    def test_keys_and_numbers(self):
        self.assertEqual([self.item().label,self.item().label],["MD-1","MD-2"])
        second=Project.objects.create(space=self.space,name="Merch Drops")
        self.assertEqual(Task.objects.create(project=second,title="x").label,"MD1-1")
        self.assertEqual(Project.objects.create(space=self.rival,name="Mallard Desk").key,"MD")
        settings=self.base+"settings/"
        self.client.post(settings,{"name":"Mallard Desk","key":"desk"})
        self.project.refresh_from_db()
        self.assertEqual(self.project.key,"DESK")
        for bad in ("MD1","1A","a-b"): self.assertEqual(self.client.post(settings,{"name":"x","key":bad}).status_code,200,bad)
        found=self.client.get("/search/",{"q":"desk-2","format":"json"}).json()["items"]
        self.assertEqual([i["detail"][:6] for i in found if i["kind"]=="Task"],["DESK-2"])

    def test_references_cross_projects_but_not_workspaces(self):
        from .markup import render
        here=self.item("Here")
        there=Task.objects.create(project=Project.objects.create(space=self.space,name="Website"),title="There")
        secret=Task.objects.create(project=Project.objects.create(space=self.rival,name="Hidden"),title="Secret")
        html=render(f"{here.label} {there.label} {secret.label} UTF-8",self.project)
        self.assertEqual(html.count("<a "),2)
        self.assertNotIn("Secret",html)

    def test_what_goes_inside_what(self):
        epic,story,bug=self.item(type="epic"),self.item(type="story"),self.item(type="bug")
        self.client.post(self.base+"quick/",{"title":"Sub","type":"subtask","parent":story.pk})
        sub=Task.objects.get(title="Sub")
        self.assertEqual(sub.parent,story)
        self.client.post(self.url(story,"fields/"),{"parent":epic.pk})
        for task,parent in ((bug,story),(epic,story),(sub,epic),(sub,"")): self.client.post(self.url(task,"fields/"),{"parent":getattr(parent,"pk",parent)})
        for task in (epic,story,bug,sub): task.refresh_from_db()
        self.assertEqual((epic.parent,story.parent,bug.parent,sub.parent),(None,epic,None,story))
        full={"title":"x","status":"todo","priority":"normal"}
        self.assertEqual(self.client.post(self.url(story),{**full,"type":"subtask","parent":bug.pk}).status_code,200)
        self.assertEqual(self.client.post(self.url(epic),{**full,"type":"task"}).status_code,200)

    def test_side_panel_changes_one_field(self):
        task=self.item(description="keep",points=3)
        self.client.post(self.url(task,"fields/"),{"assignee":self.mate.pk})
        self.client.post(self.url(task,"fields/"),{"status":"done"})
        for bad in ({"assignee":self.outsider.pk},{"status":"zzz"},{"points":"-1"}): self.client.post(self.url(task,"fields/"),bad)
        task.refresh_from_db()
        self.assertEqual((task.assignee,task.status,task.points,task.description,bool(task.completed)),(self.mate,"done",3,"keep",True))
        self.assertEqual(self.mate.notifications.get().url,self.url(task))
        self.client.post(self.url(task,"move/"),{"status":"todo"})
        task.refresh_from_db()
        self.assertIsNone(task.completed)

    def test_links_and_circles(self):
        a,b,c=self.item("A"),self.item("B"),self.item("C")
        link=lambda t,o,kind="blocks":self.client.post(self.url(t,"links/"),{"other":o.label,"kind":kind})
        link(a,b); link(b,c); link(c,a); link(a,a); link(a,c,"blocked")
        from .models import TaskLink
        self.assertEqual({(l.source.title,l.target.title) for l in TaskLink.objects.all()},{("A","B"),("B","C")})
        self.assertContains(self.client.get(self.url(b)),"Is blocked by")
        secret=Task.objects.create(project=Project.objects.create(space=self.rival,name="Hidden"),title="Secret")
        link(a,secret,"relates")
        self.client.post(self.url(a,"links/"),{"remove":TaskLink.objects.get(source=b).pk})
        self.assertEqual(TaskLink.objects.count(),2)
        self.client.post(self.url(b,"links/"),{"remove":TaskLink.objects.get(source=b).pk})
        self.assertEqual(TaskLink.objects.count(),1)

    def test_comments_mentions_and_notifications(self):
        task=self.item(assignee=self.mate)
        send=lambda body,**to:self.client.post(self.base+"comments/",{"body":body,**(to or {"task":task.pk})})
        send("Look @sam, @outsider and @viewer. <script>")
        self.assertEqual(self.mate.notifications.get().text,f"greg mentioned you on {task.label} Item")
        self.assertEqual((self.viewer.notifications.count(),self.outsider.notifications.count(),self.user.notifications.count()),(1,0,0))
        self.assertContains(self.client.get(self.url(task)),"&lt;script&gt;")
        self.client.force_login(self.mate)
        send("Done")
        self.assertEqual(self.user.notifications.count(),1)
        first=task.comments.first()
        self.assertEqual(self.client.post(f"{self.base}comments/{first.pk}/delete/").status_code,403)
        mine=self.mate.notifications.get()
        self.assertRedirects(self.client.get(f"/notifications/{mine.pk}/"),self.url(task))
        self.assertEqual(self.client.get(f"/notifications/{self.user.notifications.get().pk}/").status_code,404)
        mine.refresh_from_db()
        self.assertTrue(mine.read)
        page=self.project.pages.create(title="Runbook")
        send("On a page @greg",page=page.pk)
        self.assertContains(self.client.get(f"{self.base}knowledge/{page.pk}/"),"On a page")
        self.client.force_login(self.user)
        self.client.post(f"{self.base}comments/{first.pk}/delete/")
        self.assertEqual(task.comments.count(),1)

    def test_who_can_change_what(self):
        from .models import Comment
        task=self.item()
        note=Comment.objects.create(task=task,author=self.user,body="x")
        posts=((self.url(task),{"title":"No"}),(self.url(task,"fields/"),{"status":"done"}),(self.url(task,"links/"),{"other":"MD-1","kind":"blocks"}),(self.base+"quick/",{"title":"No"}),(self.base+"comments/",{"task":task.pk,"body":"No"}),(f"{self.base}comments/{note.pk}/delete/",{}),(self.base+"planning/new/",{}))
        for user,code in ((self.viewer,403),(self.outsider,404)):
            self.client.force_login(user)
            for url,data in posts: self.assertEqual(self.client.post(url,data).status_code,code,url)
            self.assertEqual(self.client.get(self.url(task)).status_code,200 if code==403 else 404)
        self.client.force_login(self.viewer)
        for url in (self.url(task),self.base+"planning/",self.base): self.assertNotContains(self.client.get(url),'method="post" action="/projects/')
        self.assertEqual((Task.objects.get().title,Comment.objects.count()),("Item",1))

    def test_planning_a_sprint(self):
        from .models import Sprint
        days={"starts":"2027-01-01","ends":"2027-01-14"}
        one,two=(Sprint.objects.create(project=self.project,name=n,**days) for n in ("One","Two"))
        a,b,c=self.item("A",points=3),self.item("B",points=5),self.item("C")
        sub=self.item("Sub",type="subtask",parent=a)
        epic=self.item("Epic",type="epic")
        put=lambda t,s,**more:self.client.post(f"{self.base}planning/tasks/{t.pk}/",{"sprint":getattr(s,"pk",s),**more})
        put(a,one); put(b,one,before=a.pk)
        self.assertEqual(put(epic,one).status_code,403)
        group=self.client.get(self.base+"planning/").context["groups"][0]
        self.assertEqual(([t.title for t in group["items"]],group["points"]),(["B","A"],8))
        sub.refresh_from_db()
        self.assertEqual(sub.sprint,one)
        put(c,"",before=""); 
        start=lambda s,**d:self.client.post(f"{self.base}planning/{s.pk}/",{"state":"active",**d})
        start(one); start(two)
        two.refresh_from_db()
        self.assertEqual(two.state,"planned")
        board=lambda q="":[t.title for _,_,items in self.client.get(self.base+q).context["columns"] for t in items]
        self.assertEqual(set(board()),{"A","B","Sub"})
        self.assertEqual(set(board("?scope=all")),{"A","B","C","Sub"})
        self.client.post(self.url(b,"fields/"),{"status":"done"})
        start(one,state="closed",next=two.pk)
        for t in (a,b,sub): t.refresh_from_db()
        self.assertEqual((a.sprint,b.sprint,sub.sprint),(two,one,two))

class HelpDeskBase(TestCase):
    def setUp(self):
        self.agent,self.viewer=(get_user_model().objects.create_user(n) for n in ("agent","viewer"))
        self.space=Space.objects.create(name="Support")
        Membership.objects.create(space=self.space,user=self.agent,role="owner")
        Membership.objects.create(space=self.space,user=self.viewer,role="viewer")
        self.desk=Project.objects.create(space=self.space,name="Help Desk",kind="desk",portal="open-door")
        self.base=f"/projects/{self.desk.pk}/"
        self.form={"customer":"Pat","customer_email":"pat@example.com","title":"Printer","description":"It is <b>broken</b>","priority":"high"}
    def send(self,**more):
        self.client.logout()
        response=self.client.post("/help/open-door/",{**self.form,**more})
        return response,Task.objects.order_by("-pk").first()

class HelpDeskTests(HelpDeskBase):
    def test_a_customer_sends_and_follows_a_request(self):
        response,task=self.send()
        self.assertRedirects(response,f"/help/request/{task.track}/?new=1")
        self.assertEqual((task.label,task.type,task.status,task.resolve_due-task.created),("HD-1","request","backlog",__import__("datetime").timedelta(hours=8)))
        self.assertEqual((self.agent.notifications.count(),self.viewer.notifications.count()),(1,0))
        self.client.force_login(self.agent)
        say=lambda body,how:self.client.post(self.base+"comments/",{"task":task.pk,"body":body,"send":how})
        say("Customer is difficult","note"); say("No choice made",""); say("Try again now","wait")
        task.refresh_from_db()
        self.assertTrue(task.responded and task.waiting and task.status=="todo")
        self.client.logout()
        page=self.client.get(f"/help/request/{task.track}/")
        self.assertContains(page,"Try again now")
        self.assertContains(page,"&lt;b&gt;broken")
        self.assertContains(page,"Waiting for you")
        for private in ("difficult","No choice made","agent","Support","/projects/"): self.assertNotContains(page,private)
        due=task.resolve_due
        self.client.post(f"/help/request/{task.track}/",{"body":"Still broken"})
        task.refresh_from_db()
        self.assertIsNone(task.waiting)
        self.assertGreater(task.resolve_due,due)
        Task.objects.filter(pk=task.pk).update(status="done")
        self.client.post(f"/help/request/{task.track}/",{"body":"Again"})
        task.refresh_from_db()
        self.assertEqual(task.status,"todo")
        # Messages the customer has seen can't be taken back.
        self.client.force_login(self.agent)
        self.assertEqual(self.client.post(f"{self.base}comments/{task.comments.get(body='Try again now').pk}/delete/").status_code,403)

    def test_the_form_closes_and_resists_floods(self):
        from unittest.mock import patch
        self.send(website="spam")
        self.assertEqual(Task.objects.count(),0)
        for bad in ({"customer_email":"x"},{"title":""},{"priority":"zzz"}): self.assertEqual(self.send(**bad)[0].status_code,200)
        self.send(status="done",assignee=self.agent.pk)
        self.assertEqual((Task.objects.get().status,Task.objects.get().assignee),("backlog",None))
        with patch("workspace.desk.HOURLY_REQUESTS",1): self.assertEqual(self.send()[0].status_code,429)
        for code in ("wrong","request"): self.assertEqual(self.client.get(f"/help/{code}/").status_code,404)
        self.assertEqual(self.client.get("/help/request/wrong/").status_code,404)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(self.base+"help-desk/",{"portal":"off"}).status_code,403)
        self.client.force_login(self.agent)
        self.client.post(self.base+"help-desk/",{"portal":"off"})
        self.client.logout()
        self.assertEqual(self.client.get("/help/open-door/").status_code,404)
        self.assertEqual(self.client.get("/help//").status_code,404)

    def test_queues_and_targets(self):
        from django.utils import timezone
        from datetime import timedelta
        ago=timezone.now()-timedelta(hours=50)
        make=lambda title,**more:Task.objects.create(project=self.desk,title=title,**more)
        make("Fresh"); make("Old",created=ago,assignee=self.agent); make("Paused",created=ago,responded=ago,waiting=ago); make("Solved",created=ago,status="done")
        self.client.force_login(self.agent)
        names=lambda q:{t.title for t in self.client.get(self.base+"?queue="+q).context["items"]}
        self.assertEqual({q:names(q) for q in ("open","mine","unassigned","late","waiting","resolved")},{"open":{"Fresh","Old","Paused"},"mine":{"Old"},"unassigned":{"Fresh","Paused"},"late":{"Old"},"waiting":{"Paused"},"resolved":{"Solved"}})
        self.client.post(self.base+"help-desk/",{f"{p}_{i}":h for p in ("high","normal","low") for i,h in enumerate((2,6))})
        self.desk.refresh_from_db()
        self.assertEqual(self.desk.targets["low"],[2,6])
        fresh=Task.objects.get(title="Fresh")
        self.assertContains(self.client.get(self.base+"?view=board"),"Resolved")
        self.assertEqual(self.client.get(self.base+"planning/").status_code,404)
        self.assertContains(self.client.get(f"{self.base}tasks/{fresh.pk}/"),fresh.track)
        self.client.force_login(self.viewer)
        self.assertNotContains(self.client.get(f"{self.base}tasks/{fresh.pk}/"),fresh.track)

    def test_creating_a_help_desk(self):
        self.client.force_login(self.agent)
        self.client.post(f"/spaces/{self.space.pk}/projects/new/",{"name":"IT Support","kind":"desk"})
        desk=Project.objects.get(name="IT Support")
        self.assertEqual((desk.kind,desk.key,desk.portal),("desk","IS",""))
        self.assertEqual(self.client.post(f"/projects/{desk.pk}/new/",{"title":"By phone","status":"backlog","priority":"low","customer":"Lee"}).status_code,302)
        self.assertEqual(desk.task_set.get().customer,"Lee")

class ColumnTests(WorkItemBase):
    def setUp(self):
        super().setUp()
        from .models import Column
        self.columns=[Column.objects.create(project=self.project,name=n,category=c,position=i) for i,(n,c) in enumerate((("Ideas","backlog"),("Ready","todo"),("Doing","doing"),("Review","doing"),("Shipped","done")))]
        self.project=Project.objects.get(pk=self.project.pk)
    def names(self,q=""): return {c.name:[t.title for t in items] for c,_,items in self.client.get(self.base+q).context["columns"]}
    def save(self,rows,**more):
        data={}
        for i,(column,name,kind,limit) in enumerate(rows): data|={f"id_{i}":getattr(column,"pk",""),f"name_{i}":name,f"category_{i}":kind,f"limit_{i}":limit}
        return self.client.post(self.base+"columns/",{**data,**more})
    def rows(self): return [(c,c.name,c.category,"") for c in self.columns]

    def test_moving_between_columns_with_the_same_meaning(self):
        a,b=self.item("A",status="doing"),self.item("B",status="doing")
        self.assertEqual(self.names()["Doing"],["A","B"])
        review=self.columns[3]
        self.client.post(self.url(a,"move/"),{"status":review.pk,"before":""})
        self.client.post(self.url(b,"fields/"),{"status":review.pk})
        a.refresh_from_db()
        self.assertEqual((a.status,a.get_status_display(),self.names()["Review"],self.names()["Doing"]),("doing","Review",["A","B"],[]))
        self.assertIn("Moved from Doing to Review",a.events.values_list("action",flat=True))
        self.assertContains(self.client.get(self.url(b)),"Status is now Review")
        self.client.post(self.url(b,"move/"),{"status":review.pk,"before":a.pk})
        self.assertEqual(self.names()["Review"],["B","A"])
        full={"title":"A","type":"task","priority":"normal"}
        self.client.post(self.url(a),{**full,"status":self.columns[4].pk})
        a.refresh_from_db()
        self.assertEqual((a.status,a.column,bool(a.completed)),("done",self.columns[4],True))
        self.assertEqual(self.client.post(self.url(a),{**full,"status":"zzz"}).status_code,200)

    def test_a_plain_status_from_an_app_picks_the_first_column(self):
        from .ecosystem import create_integration_token
        _,raw=create_integration_token(self.space,"App",["tasks:read","tasks:write"],self.user)
        auth={"HTTP_AUTHORIZATION":"Bearer "+raw}
        task=self.item("A",status="doing",column=self.columns[3])
        send=lambda status:self.client.patch(f"/api/v1/tasks/{task.pk}/",json.dumps({"status":status}),content_type="application/json",**auth).json()["item"]
        self.assertEqual((send("doing")["column"],send("done")["column"],send("doing")["column"]),("Review","Shipped","Doing"))
        self.assertEqual(self.client.get("/api/v1/tasks/?status=doing",**auth).json()["items"][0]["status"],"doing")

    def test_changing_the_columns_loses_no_work(self):
        a,b,c=self.item("A",status="doing"),self.item("B",status="doing",column=self.columns[3]),self.item("C",status="backlog")
        rows=self.rows()
        rows[2],rows[3]=rows[3],rows[2]
        self.save(rows)
        self.assertEqual((self.names()["Doing"],self.names()["Review"]),(["A"],["B"]))
        # Without the Ideas column its work shows in the nearest open one; without Review, in Doing.
        self.save(rows[1:],remove=1)
        found=self.names()
        self.assertEqual((list(found),found["Ready"],found["Doing"]),(["Ready","Doing","Shipped"],["C"],["A","B"]))
        shipped=[(self.columns[1],"Ready","todo","1"),(self.columns[2],"Doing","done",""),(self.columns[4],"Shipped","done","")]
        self.save(shipped)
        a.refresh_from_db()
        self.assertEqual((a.status,bool(a.completed),self.names()["Doing"]),("done",True,["A","B"]))
        self.save([],standard=1)
        self.assertEqual(self.names()["Done"],["A","B"])

    def test_columns_are_checked_and_only_for_managers(self):
        before=list(self.project.columns.values_list("name",flat=True))
        for bad in ([(None,"Only","done","")],[(None,"A","todo",""),(None,"a","done","")],[(None,"A","zzz",""),(None,"B","done","")],[(None,"A","todo","0"),(None,"B","done","")],[(None,"A","todo",""),(None,"B","doing","")]): self.save(bad)
        self.assertEqual(list(self.project.columns.values_list("name",flat=True)),before)
        for user,code in ((self.mate,403),(self.viewer,403),(self.outsider,404)):
            self.client.force_login(user)
            self.assertEqual(self.save(self.rows()).status_code,code)
        from .models import Column
        other=Project.objects.create(space=self.rival,name="Hidden")
        theirs=Column.objects.create(project=other,name="Theirs",category="todo")
        self.client.force_login(self.user)
        self.save([(theirs,"Taken","todo",""),*self.rows()])
        theirs.refresh_from_db()
        self.assertEqual((theirs.name,theirs.project),("Theirs",other))
        self.assertEqual(self.client.post(self.url(self.item(),"move/"),{"status":theirs.pk}).status_code,403)

class FilterTests(WorkItemBase):
    def test_saved_filters(self):
        from .models import SavedFilter
        self.item("Bug",type="bug")
        save=lambda name,query,**more:self.client.post(self.base+"filters/",{"name":name,"query":query,**more})
        self.assertRedirects(save("Bugs","type=bug&evil=1&q="),self.base+"?type=bug")
        save("Team","priority=high&type=bug",shared=1)
        page=self.client.get(self.base+"?type=bug")
        self.assertEqual((page.context["current_filter"].name,len(page.context["saved_filters"])),("Bugs",2))
        self.client.force_login(self.viewer)
        self.assertEqual([f.name for f in self.client.get(self.base).context["saved_filters"]],["Team"])
        self.assertEqual(save("Mine","q=x",shared=1).status_code,403)
        save("Mine","q=x")
        bugs,team=SavedFilter.objects.get(name="Bugs"),SavedFilter.objects.get(name="Team")
        self.assertEqual([self.client.post(self.base+"filters/",{"delete":f.pk}).status_code for f in (bugs,team)],[404,403])
        self.client.force_login(self.outsider)
        self.assertEqual(save("No","q=x").status_code,404)
        self.client.force_login(self.user)
        self.client.post(self.base+"filters/",{"delete":team.pk})
        self.assertEqual(set(SavedFilter.objects.values_list("name",flat=True)),{"Bugs","Mine"})

class ReportTests(WorkItemBase):
    def test_burndown_and_velocity(self):
        from datetime import timedelta
        from django.utils import timezone
        from .models import Sprint
        now=timezone.now(); today=timezone.localdate()
        sprint=Sprint.objects.create(project=self.project,name="One",starts=today-timedelta(days=3),ends=today+timedelta(days=3))
        a,b,c=(self.item(n,points=p,sprint=sprint) for n,p in (("A",3),("B",5),("C",2)))
        self.item("Sub",type="subtask",parent=a,points=9,sprint=sprint)
        go=lambda state:self.client.post(f"{self.base}planning/{sprint.pk}/",{"state":state})
        go("active")
        Sprint.objects.filter(pk=sprint.pk).update(started=now-timedelta(days=3))
        Task.objects.filter(pk__in=[a.pk,b.pk]).update(sprinted=now-timedelta(days=4))
        Task.objects.filter(pk=c.pk).update(sprinted=now-timedelta(days=1))
        Task.objects.filter(pk=a.pk).update(status="done",completed=now-timedelta(days=2))
        chart=self.client.get(self.base+"reports/").context["chart"]
        self.assertEqual(([d["value"] for d in chart["dots"]],chart["unit"],chart["total"]),([8,8,5,7,7],"points",10))
        go("closed")
        sprint.refresh_from_db(); b.refresh_from_db()
        self.assertEqual((sprint.committed,b.sprint,len(sprint.record)),({"points":10,"items":3},None,3))
        page=self.client.get(self.base+"reports/")
        self.assertEqual([d["value"] for d in page.context["chart"]["dots"]],[8,8,5,7,7])
        self.assertEqual([(g["first"],g["second"]) for g in page.context["velocity"]["groups"]],[(10,3)])
        self.assertEqual((page.context["pace"],page.context["backlog"],page.context["sprints_left"]),("3",7,3))
        self.assertContains(page,"about 3 more sprints")

    def test_a_sprint_from_before_records(self):
        from .models import Sprint
        old=Sprint.objects.create(project=self.project,name="Old",starts="2026-01-01",ends="2026-01-14",state="closed")
        self.item("Done",points=4,sprint=old,status="done")
        page=self.client.get(self.base+"reports/")
        self.assertContains(page,"before daily numbers were kept")
        self.assertContains(page,"Not recorded")
        self.assertEqual(page.context["pace"],"4")

    def test_empty_and_private(self):
        self.assertContains(self.client.get(self.base+"reports/"),"No sprints")
        self.assertEqual(self.client.get(self.base+"reports/?sprint=zzz&days=x").status_code,200)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.base+"reports/").status_code,404)

class HelpCenterTests(HelpDeskBase):
    def file(self,name="photo.png",data=PNG):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile(name,data)
    def page(self,title,body="",**more): return self.desk.pages.create(title=title,body=body,**more)

    def test_articles_show_only_what_is_public(self):
        from .models import Attachment
        secret=self.page("Staff notes","private words")
        article=self.page("Reset a code","See [[Staff notes]] and [[Wifi]] and HD-1")
        wifi=self.page("Wifi","Office is fast",public=True)
        shown,hidden=(Attachment.objects.create(project=self.desk,page=p,name="a.png",kind="image/png",size=1,data=PNG) for p in (article,secret))
        article.body+=f"\n\n![x](/projects/{self.desk.pk}/knowledge/files/{shown.pk}/)"
        article.save()
        Task.objects.create(project=self.desk,title="Someone's request")
        self.client.force_login(self.agent)
        toggle=lambda page,on:self.client.post(f"{self.base}knowledge/{page.pk}/public/",{"public":on})
        toggle(article,1)
        self.client.logout()
        listing=self.client.get("/help/open-door/")
        self.assertEqual({p.title for p in listing.context["articles"]},{"Reset a code","Wifi"})
        self.assertEqual({p.title for p in self.client.get("/help/open-door/?q=office").context["articles"]},{"Wifi"})
        self.assertEqual(len(self.client.get("/help/open-door/?q=private").context["articles"]),0)
        read=self.client.get(f"/help/open-door/articles/{article.pk}/")
        self.assertContains(read,f'src="/help/open-door/files/{shown.pk}/"')
        self.assertContains(read,f'href="/help/open-door/articles/{wifi.pk}/"')
        for private in ("/projects/","Someone","Support","agent"): self.assertNotContains(read,private)
        self.assertEqual(self.client.get(f"/help/open-door/files/{shown.pk}/").status_code,200)
        for url in (f"articles/{secret.pk}/",f"files/{hidden.pk}/"): self.assertEqual(self.client.get("/help/open-door/"+url).status_code,404,url)
        self.assertEqual(self.client.get(f"/help/wrong/articles/{article.pk}/").status_code,404)
        for user,code in ((self.viewer,403),(self.agent,302)):
            self.client.force_login(user)
            self.assertEqual(toggle(article,0).status_code,code)
        self.client.logout()
        self.assertEqual(self.client.get(f"/help/open-door/articles/{article.pk}/").status_code,404)
        self.assertEqual(self.client.get(f"/help/open-door/files/{shown.pk}/").status_code,404)
        Project.objects.filter(pk=self.desk.pk).update(portal="")
        self.assertEqual(self.client.get(f"/help/open-door/articles/{wifi.pk}/").status_code,404)

    def test_files_reach_the_other_side_but_notes_do_not(self):
        from .models import Attachment
        _,task=self.send(files=[self.file(),self.file("log.txt",b"x")])
        self.assertEqual(task.files.count(),2)
        track=f"/help/request/{task.track}/"
        self.client.post(track,{"body":"","files":[self.file("more.svg",b"<svg/>")]})
        self.client.force_login(self.agent)
        say=lambda how,name:self.client.post(self.base+"comments/",{"task":task.pk,"body":"","send":how,"files":[self.file(name)]})
        say("reply","answer.png"); say("note","internal.png")
        self.assertContains(self.client.get(f"{self.base}tasks/{task.pk}/"),"internal.png")
        ids=dict(Attachment.objects.values_list("name","pk"))
        self.client.logout()
        page=self.client.get(track)
        for name in ("photo.png","log.txt","more.svg","answer.png"):
            self.assertContains(page,name)
            self.assertEqual(self.client.get(f"{track}files/{ids[name]}/").status_code,200,name)
        self.assertNotContains(page,"internal.png")
        self.assertEqual(self.client.get(f"{track}files/{ids['internal.png']}/").status_code,404)
        self.assertIn("attachment",self.client.get(f"{track}files/{ids['more.svg']}/")["Content-Disposition"])
        _,other=self.send()
        self.assertEqual(self.client.get(f"/help/request/{other.track}/files/{ids['photo.png']}/").status_code,404)
        team=f"{self.base}knowledge/files/{ids['photo.png']}/"
        self.assertEqual(self.client.get(team).status_code,302)
        self.client.force_login(self.viewer)
        self.assertEqual((self.client.get(team).status_code,self.client.post(team+"delete/").status_code),(200,403))
        self.client.force_login(get_user_model().objects.create_user("stranger"))
        self.assertEqual(self.client.get(team).status_code,404)
        mate=get_user_model().objects.create_user("mate")
        Membership.objects.create(space=self.space,user=mate,role="member")
        self.client.force_login(mate)
        self.assertEqual(self.client.post(team+"delete/").status_code,403)
        self.client.force_login(self.agent)
        self.client.post(team+"delete/")
        self.assertFalse(Attachment.objects.filter(pk=ids["photo.png"]).exists())
        # Tidying up after pages must never take a request's files.
        from . import files
        from django.utils import timezone
        Attachment.objects.update(created=timezone.now()-__import__("datetime").timedelta(days=3))
        files.tidy(self.desk)
        self.assertEqual(Attachment.objects.count(),4)

    def test_too_much_is_refused_and_the_words_stay(self):
        from unittest.mock import patch
        response,task=self.send(files=[self.file()]*6)
        self.assertContains(response,"up to 5 files")
        self.assertContains(response,"It is &lt;b&gt;broken")
        self.assertIsNone(task)
        for name in ("FILE_LIMIT","CUSTOMER_LIMIT","CUSTOMER_HOURLY","SPACE_LIMIT"):
            with patch("workspace.files."+name,3): self.assertEqual(self.send(files=[self.file()])[1],None,name)
        _,task=self.send()
        with patch("workspace.files.FILE_LIMIT",3):
            self.assertContains(self.client.post(f"/help/request/{task.track}/",{"body":"Long story","files":[self.file()]}),"Long story</textarea>")
            self.client.force_login(self.agent)
            back=self.client.post(self.base+"comments/",{"task":task.pk,"body":"Long answer","send":"reply","files":[self.file()]},follow=True)
        self.assertContains(back,"Long answer</textarea>")
        self.assertEqual(task.comments.count(),0)
        self.assertNotContains(self.client.get(f"{self.base}tasks/{task.pk}/"),"Long answer")

    def test_saved_replies(self):
        _,task=self.send()
        self.client.force_login(self.agent)
        url=self.base+"replies/"
        self.client.post(url,{"title":"Hello","body":"Hi {name}, about {number} {other}"})
        self.page("Wifi","x",public=True)
        page=self.client.get(f"{self.base}tasks/{task.pk}/")
        self.assertContains(page,"Hi Pat, about HD-1 {other}")
        self.assertContains(page,"http://testserver/help/open-door/articles/")
        reply=self.desk.replies.get()
        self.client.post(url,{"reply":reply.pk,"title":"","body":"x"})
        self.client.post(url,{"reply":reply.pk,"title":"Bye","body":"x"})
        self.assertEqual(self.desk.replies.get().title,"Bye")
        self.client.force_login(self.viewer)
        self.assertEqual((self.client.get(url).status_code,self.client.post(url,{"title":"a","body":"b"}).status_code),(200,403))
        self.client.force_login(self.agent)
        elsewhere=Project.objects.create(space=Space.objects.create(name="Rival"),name="Desk",kind="desk")
        theirs=elsewhere.replies.create(title="Theirs",body="x")
        self.assertEqual((self.client.post(url,{"reply":theirs.pk,"delete":1}).status_code,self.client.get(f"/projects/{elsewhere.pk}/replies/").status_code),(404,404))
        self.client.post(url,{"reply":reply.pk,"delete":1})
        self.assertFalse(self.desk.replies.exists())

    def test_numbers(self):
        from datetime import timedelta
        from django.utils import timezone
        now=timezone.now()
        make=lambda ago,**more:Task.objects.create(project=self.desk,title="x",created=now-timedelta(hours=ago),**more)
        fast=make(40,responded=now-timedelta(hours=39),assignee=self.agent,status="done"); slow=make(50,responded=now-timedelta(hours=40)); make(24*60)
        Task.objects.filter(pk=fast.pk).update(completed=now-timedelta(hours=30))
        self.client.force_login(self.agent)
        got=self.client.get(self.base+"reports/").context
        self.assertEqual([got[k] for k in ("received","resolved","open","late","first_reply","first_share","solution","solution_share")],[2,1,2,2,"5.5 hours","50%","10 hours","100%"])
        self.assertEqual(got["people"],[("agent",1,"10 hours","–")])
        self.assertEqual(self.client.get(self.base+"reports/?days=90").context["received"],3)
        for g in ("7","30","90"): self.assertEqual(sum(x["first"] for x in self.client.get(self.base+"reports/?days="+g).context["chart"]["groups"]),2 if g!="90" else 3)

    def test_customers_see_the_sites_time(self):
        from datetime import datetime, timezone as tz
        SiteConfiguration=__import__("workspace.models",fromlist=["x"]).SiteConfiguration
        SiteConfiguration.objects.update_or_create(pk=1,defaults={"timezone":"America/New_York"})
        _,task=self.send()
        Task.objects.filter(pk=task.pk).update(created=datetime(2026,12,30,4,53,tzinfo=tz.utc))
        self.assertContains(self.client.get(f"/help/request/{task.track}/"),"29 Dec 2026, 23:53")

class NameTests(TestCase):
    def test_an_older_signing_key_still_opens_what_it_signed(self):
        import os, subprocess, sys
        code="from django.core import signing; import django; django.setup(); from django.conf import settings; old=settings.SECRET_KEY_FALLBACKS[0]; assert old!=settings.SECRET_KEY and len(settings.SECRET_KEY)==128; print(signing.loads(signing.dumps('hello',key=old)))"
        env={**os.environ,"DJANGO_SETTINGS_MODULE":"app.settings","VERCEL":"1","PGHOST":"db.example","PGPASSWORD":"a-long-database-password","SECRET_KEY":"","DEBUG":"0"}
        for name in ("DB_HOST","DB_PASSWORD"): env.pop(name,None)
        self.assertEqual(subprocess.run([sys.executable,"-c",code],env=env,capture_output=True,text=True).stdout.strip(),"hello")

class RatingTests(HelpDeskBase):
    def setUp(self):
        super().setUp()
        self.send()
        self.task=Task.objects.get()
        self.page=f"/help/request/{self.task.track}/"
    def solve(self): Task.objects.filter(pk=self.task.pk).update(status="done",completed="2026-12-30T10:00Z",assignee=self.agent)
    def test_customer_rates_a_resolved_request(self):
        from .models import Notification
        self.assertNotContains(self.client.get(self.page),"How did we do?")
        self.client.post(self.page,{"rating":"good"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.rating,"")
        self.solve()
        self.assertContains(self.client.get(self.page),"How did we do?")
        Notification.objects.all().delete()
        self.client.post(self.page,{"rating":"bad","note":"Slow <b>reply</b>"})
        self.task.refresh_from_db()
        self.assertEqual((self.task.rating,self.task.rating_note,self.task.status),("bad","Slow <b>reply</b>","done"))
        self.assertEqual(list(Notification.objects.values_list("user__username",flat=True)),["agent"])
        self.client.post(self.page,{"rating":"bad","note":"Slow <b>reply</b>"})
        self.assertEqual(Notification.objects.count(),1)
        self.client.post(self.page,{"rating":"superb"})
        self.task.refresh_from_db()
        self.assertEqual(self.task.rating,"bad")
        for n in range(8): self.client.post(self.page,{"rating":"good","note":str(n)})
        self.assertEqual(self.task.events.filter(action__startswith="Rated").count(),5)
    def test_team_sees_ratings(self):
        self.solve()
        self.client.post(self.page,{"rating":"bad","note":"Slow <b>reply</b>"})
        self.client.force_login(self.agent)
        report=self.client.get(self.base+"reports/")
        self.assertContains(report,"0% satisfied")
        self.assertContains(report,"Slow &lt;b&gt;reply")
        self.assertContains(self.client.get(self.base+"?queue=resolved"),"Not good")
        self.assertContains(self.client.get(f"{self.base}tasks/{self.task.pk}/"),"Not good")

class CustomFieldTests(WorkItemBase):
    def setUp(self):
        super().setUp()
        from .models import CustomField
        make=lambda n,name,kind,**more:CustomField.objects.create(project=self.project,name=name,kind=kind,position=n,**more)
        self.text,self.number,self.date,self.choice,self.check=make(0,"Version","text"),make(1,"Site","number"),make(2,"Opens","date"),make(3,"Size","choice",options=["Small","Large"]),make(4,"Paid","check")
    def set(self,task,field,value):
        response=self.client.post(self.url(task,"fields/"),{field.key:value})
        task.refresh_from_db()
        return response
    def test_side_panel_saves_each_type(self):
        task=self.item()
        for field,value in ((self.text,"1.2"),(self.number,"3.5"),(self.date,"2027-01-04"),(self.choice,"Large"),(self.check,"no")): self.set(task,field,value)
        self.assertEqual(task.custom,{self.text.key:"1.2",self.number.key:3.5,self.date.key:"2027-01-04",self.choice.key:"Large",self.check.key:False})
        self.assertEqual(list(task.events.values_list("action",flat=True))[-1],"Paid is now No")
        for field,value in ((self.number,"many"),(self.choice,"Huge"),(self.date,"soon")): self.set(task,field,value)
        self.assertEqual(task.custom[self.number.key],3.5)
        events=task.events.count()
        self.set(task,self.number,"3.50")
        self.assertEqual(task.events.count(),events)
        self.set(task,self.text,"")
        self.assertNotIn(self.text.key,task.custom)
        page=self.client.get(self.url(task))
        self.assertContains(page,'value="2027-01-04"')
        self.assertContains(page,'value="3.5"')
        self.client.force_login(self.viewer)
        self.assertEqual(self.set(task,self.text,"x").status_code,403)
        self.assertContains(self.client.get(self.url(task)),"4 Jan 2027")
        self.client.force_login(self.outsider)
        self.assertEqual(self.set(task,self.text,"x").status_code,404)
    def test_edit_form_and_a_choice_that_is_gone(self):
        self.client.post(self.base+"new/",{"title":"Made","status":"todo","priority":"normal",self.choice.key:"Large",self.number.key:"4"})
        task=Task.objects.get(title="Made")
        self.assertEqual(task.custom,{self.choice.key:"Large",self.number.key:4})
        self.choice.options=["Small"]
        self.choice.save()
        self.client.post(self.url(task,"edit/"),{"title":"Made","status":"todo","priority":"normal",self.choice.key:"Large"})
        task.refresh_from_db()
        self.assertEqual(task.custom,{self.choice.key:"Large"})
    def test_filter_and_saved_filter(self):
        a,b=self.item("Alpha"),self.item("Beta")
        self.set(a,self.choice,"Large")
        self.set(b,self.check,"no")
        self.assertEqual([t.title for t in self.client.get(self.base+f"?view=list&{self.choice.key}=Large").context["items"]],["Alpha"])
        self.assertEqual([t.title for t in self.client.get(self.base+f"?view=list&{self.check.key}=no").context["items"]],["Beta"])
        self.client.post(self.base+"filters/",{"name":"Big","query":f"{self.choice.key}=Large&junk=1&f1x=2"})
        self.assertEqual(self.project.saved_filters.get().query,f"{self.choice.key}=Large")
    def form(self,**more):
        rows={}
        for i,f in enumerate(self.project.custom_fields.all()): rows|={f"id_{i}":f.pk,f"name_{i}":f.name,f"kind_{i}":f.kind,f"options_{i}":", ".join(f.options)}
        return {**rows,**more}
    def test_settings(self):
        url=self.base+"fields/"
        self.client.post(url,self.form(name_20="Colour",kind_20="choice",options_20="Red, Blue,Red"))
        added=self.project.custom_fields.last()
        self.assertEqual((added.name,added.options,added.ask),("Colour",["Red","Blue"],""))
        for wrong in ({"name_20":"version","kind_20":"text"},{"name_20":"New","kind_20":"choice"},{"name_20":"New","kind_20":"magic"}):
            self.client.post(url,self.form(**wrong))
            self.assertEqual(self.project.custom_fields.count(),6)
        self.client.post(url,self.form(kind_0="number",up="1"))
        self.assertEqual([(f.name,f.kind) for f in self.project.custom_fields.all()][:2],[("Site","number"),("Version","text")])
        task=self.item()
        self.set(task,self.text,"9")
        self.set(task,self.check,"yes")
        self.client.post(url,{**self.form(),"name_1":""})
        self.assertEqual(self.project.custom_fields.count(),6)
        self.client.post(url,self.form(remove=[f.name for f in self.project.custom_fields.all()].index("Version")))
        self.project.refresh_from_db()
        self.assertFalse(self.project.custom_fields.filter(name="Version").exists())
        task.refresh_from_db()
        self.assertEqual(task.custom,{self.check.key:True})
        self.client.force_login(self.mate)
        self.assertEqual(self.client.post(url,self.form()).status_code,403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(url,self.form()).status_code,404)

class RequestFieldTests(HelpDeskBase):
    def test_customers_fill_in_what_is_asked(self):
        from .models import CustomField
        make=lambda name,ask,**more:CustomField.objects.create(project=self.desk,name=name,ask=ask,**{"kind":"text",**more})
        site,inside,size=make("Site number","required"),make("Margin",""),make("Rig","optional",kind="choice",options=["Van","Trailer"])
        page=self.client.get("/help/open-door/")
        self.assertContains(page,"Site number")
        self.assertNotContains(page,"Margin")
        _,none=self.send()
        self.assertIsNone(none)
        _,task=self.send(**{site.key:"14",inside.key:"99",size.key:"Van"})
        self.assertEqual(task.custom,{site.key:"14",size.key:"Van"})
        task.custom={**task.custom,inside.key:"secret margin"}
        task.save()
        seen=self.client.get(f"/help/request/{task.track}/")
        self.assertContains(seen,"14")
        self.assertNotContains(seen,"secret margin")

class APIWorkBase(WorkItemBase):
    def setUp(self):
        super().setUp()
        self.auth=self.connect("Paperclip","tasks:read","tasks:write")
        self.client.logout()
    def connect(self,name,*scopes):
        from .ecosystem import create_integration_token
        self.token,raw=create_integration_token(self.space,name,scopes,self.user)
        return {"HTTP_AUTHORIZATION":"Bearer "+raw}
    def call(self,method,path,body=None,auth=None):
        response=getattr(self.client,method)("/api/v1/"+path,data=json.dumps(body) if body is not None else None,content_type="application/json",**(auth or self.auth))
        return response.status_code,response.json()
    def make(self,**body): return self.call("post","tasks/",{"project_id":self.project.pk,"title":"New",**body})

class APIWorkTests(APIWorkBase):
    def test_types_points_and_parents(self):
        status,epic=self.make(type="epic")
        self.assertEqual(status,201)
        _,story=self.make(type="story",points=5,parent_id=epic["item"]["id"])
        self.assertEqual((story["item"]["type"],story["item"]["points"],story["item"]["parent_id"]),("story",5,epic["item"]["id"]))
        from .models import Sprint
        sprint=Sprint.objects.create(project=self.project,name="One",starts="2027-01-01",ends="2027-01-10")
        Task.objects.filter(pk=story["item"]["id"]).update(sprint=sprint)
        _,sub=self.make(type="subtask",parent_id=int(story["item"]["id"]))
        self.assertEqual(Task.objects.get(pk=sub["item"]["id"]).sprint,sprint)
        foreign=Task.objects.create(project=Project.objects.create(space=self.rival,name="Secret"),title="Theirs")
        for wrong in ({"type":"subtask"},{"type":"request"},{"type":["epic"]},{"points":-1},{"points":True},{"points":"3"},{"points":1000},{"parent_id":foreign.pk},{"parent_id":True},{"parent_id":"1;"},{"type":"epic","parent_id":epic["item"]["id"]}):
            self.assertEqual(self.make(**wrong)[0],400,wrong)
        path=f"tasks/{story['item']['id']}/"
        self.assertEqual(self.call("patch",path,{"type":"epic","parent_id":None})[0],400)
        self.assertEqual(self.call("patch",path,{"parent_id":sub["item"]["id"]})[0],400)
        self.assertEqual(self.call("patch",path,{"points":None,"parent_id":None})[1]["item"]["points"],None)
        self.assertEqual(self.call("patch",f"tasks/{epic['item']['id']}/",{"title":"Renamed"})[1]["item"]["type"],"epic")
        self.assertEqual(Task.objects.get(pk=story["item"]["id"]).sprint,sprint)
    def test_own_fields(self):
        from .models import CustomField
        CustomField.objects.create(project=self.project,name="Size",kind="choice",options=["Small","Large"])
        CustomField.objects.create(project=self.project,name="Paid",kind="check",position=1)
        CustomField.objects.create(project=self.project,name="Site",kind="number",position=2)
        _,made=self.make(fields={"size":"Large","Paid":True,"Site":4.5})
        self.assertEqual(made["item"]["fields"],{"Size":"Large","Paid":True,"Site":4.5})
        for wrong in ({"Size":"Huge"},{"Nope":"x"},{"Paid":"yes"},{"Site":True},{"Site":"4"},["Size"],{"Size":3}): self.assertEqual(self.make(fields=wrong)[0],400,wrong)
        self.assertEqual(self.call("patch",f"tasks/{made['item']['id']}/",{"fields":{"Size":None}})[1]["item"]["fields"],{"Size":None,"Paid":True,"Site":4.5})
        self.assertEqual(self.call("get","projects/")[1]["items"][0]["fields"][0],{"name":"Size","type":"choice","options":["Small","Large"]})
    def test_comments(self):
        from .models import Notification
        task=self.item(assignee=self.mate)
        path=f"tasks/{task.pk}/comments/"
        status,made=self.call("post",path,{"body":"Done, @greg","external_id":"c-1"})
        self.assertEqual((status,made["item"]["app"],made["item"]["author"]),(201,"Paperclip",None))
        self.assertEqual(self.call("post",path,{"body":"Done, @greg","external_id":"c-1"})[1]["replayed"],True)
        self.assertEqual(sorted(Notification.objects.values_list("user__username",flat=True)),["greg","sam"])
        self.assertEqual(len(self.call("get",path)[1]["items"]),1)
        for wrong in ({"body":" "},{"body":3},{"body":"x","public":True},{"body":"x","public":1},{"body":"x","author":"greg"},{}): self.assertEqual(self.call("post",path,wrong)[0],400,wrong)
        reader=self.connect("Reader","tasks:read")
        self.assertEqual(self.call("post",path,{"body":"x"},reader)[0],401)
        theirs=Task.objects.create(project=Project.objects.create(space=self.rival,name="Secret"),title="Theirs")
        for method,body in (("get",None),("post",{"body":"x"})): self.assertEqual(self.call(method,f"tasks/{theirs.pk}/comments/",body)[0],404)
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.url(task)),"Paperclip")
        self.project.archived="2026-12-30T00:00Z"
        self.project.save()
        self.assertEqual(self.call("post",path,{"body":"x"})[0],403)
    def test_public_reply_on_a_request(self):
        desk=Project.objects.create(space=self.space,name="Desk",kind="desk",portal="door")
        task=Task.objects.create(project=desk,title="Help",customer="Pat")
        self.call("post",f"tasks/{task.pk}/comments/",{"body":"Internal thought"})
        task.refresh_from_db()
        self.assertIsNone(task.responded)
        self.call("post",f"tasks/{task.pk}/comments/",{"body":"Try again now","public":True})
        task.refresh_from_db()
        self.assertTrue(task.responded and task.status=="todo")
        page=self.client.get(f"/help/request/{task.track}/")
        self.assertContains(page,"Try again now")
        self.assertNotContains(page,"Internal thought")
        self.assertNotContains(page,"Paperclip")
        self.assertEqual(self.call("patch",f"tasks/{task.pk}/",{"points":3})[0],400)

class WebhookTests(APIWorkBase):
    """Against a real server on this computer, so signing and sending are checked for real."""
    SECRET="a-secret-that-only-both-sides-know-1"
    def setUp(self):
        import http.server, threading
        from .models import SiteConfiguration
        super().setUp()
        SiteConfiguration.objects.update_or_create(pk=1,defaults={"private_webhooks":True})
        self.got,self.answer=got,answer=[],[200]
        class Receiver(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.path,dict(self.headers),self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(answer[0])
                if answer[0]==302: self.send_header("Location","/elsewhere")
                self.end_headers()
            def log_message(self,*_): pass
        server=http.server.ThreadingHTTPServer(("127.0.0.1",0),Receiver)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.address=f"http://127.0.0.1:{server.server_port}/hook"
    def types(self): return [e["type"] for _,_,body in self.got for e in json.loads(body)["events"]]
    def on(self,url=None): return self.call("put","webhook/",{"url":url or self.address,"secret":self.SECRET})
    def test_an_app_hears_of_changes_but_not_its_own(self):
        import hashlib, hmac
        status,made=self.on()
        self.assertEqual((status,made["item"]["active"],self.types()),(200,True,["ping"]))
        self.got.clear()
        self.make()
        self.assertEqual(self.types(),[])
        task=Task.objects.get()
        self.client.force_login(self.user)
        self.client.post(self.url(task,"move/"),{"status":"done"})
        self.client.post(self.base+"comments/",{"task":task.pk,"body":"Hi"})
        self.client.post(self.base+"knowledge/new/",{"title":"Plan","body":"x"})
        self.assertEqual(self.types(),["task.updated","comment.created"])
        _,headers,body=self.got[0]
        event=json.loads(body)["events"][0]
        self.assertEqual((event["task_id"],event["status"],event["key"]),(str(task.pk),"done",task.label))
        self.assertNotIn(b"title",body)
        stamp,signature=(part.split("=")[1] for part in headers["MallardDesk-Signature"].split(","))
        self.assertEqual(signature,hmac.new(self.SECRET.encode(),stamp.encode()+b"."+body,hashlib.sha256).hexdigest())
        self.assertEqual(self.token.webhook.events.count(),0)
    def test_failures_wait_and_are_tried_again(self):
        from .models import Notification, Webhook
        self.on()
        self.answer[0]=500
        self.client.force_login(self.user)
        task=self.item()
        self.assertEqual(self.token.webhook.events.count(),1)
        self.client.post(self.url(task,"move/"),{"status":"todo"})
        hook=Webhook.objects.get()
        self.assertEqual((hook.failures,hook.events.count(),hook.busy),(1,2,None))
        self.got.clear()
        self.client.post(self.url(task,"move/"),{"status":"doing"})
        self.assertEqual(self.got,[])
        self.answer[0]=200
        Webhook.objects.update(retry_at="2026-01-01T00:00Z")
        self.call("get","tasks/")
        self.assertEqual(self.types(),["task.created","task.updated"])
        hook.refresh_from_db()
        self.assertEqual((hook.failures,hook.problem,hook.events.count()),(0,"",0))
        self.answer[0]=302
        self.client.post(self.url(task,"move/"),{"status":"done"})
        self.assertFalse(any(path=="/elsewhere" for path,_,_ in self.got))
        Webhook.objects.update(retry_at="2026-01-01T00:00Z",failing="2026-01-01T00:00Z")
        Notification.objects.all().delete()
        self.call("get","tasks/")
        hook.refresh_from_db()
        self.assertEqual((hook.active,hook.events.count(),Notification.objects.get().user),(False,0,self.user))
    def test_a_rolled_back_change_is_not_told(self):
        from django.db import transaction
        self.on()
        with self.assertRaises(ValueError), transaction.atomic():
            self.item()
            raise ValueError()
        self.assertEqual(self.token.webhook.events.count(),0)
    def test_ended_connections_hear_nothing(self):
        from .models import Webhook
        self.on()
        self.got.clear()
        type(self.token).objects.update(expires_at="2026-01-01T00:00Z")
        self.client.force_login(self.user)
        self.client.post(self.base+"new/",{"title":"Quiet","status":"todo","priority":"normal"})
        self.assertEqual((self.got,self.token.webhook.events.count()),([],0))
        self.client.post(f"/spaces/{self.space.pk}/integrations/{self.token.pk}/revoke/")
        self.assertFalse(Webhook.objects.exists())
    def test_addresses(self):
        from django.test import override_settings
        from .models import SiteConfiguration, Webhook
        self.assertEqual(self.call("put","webhook/",{"url":self.address,"secret":"short"})[0],400)
        self.answer[0]=404
        self.assertEqual(self.on()[0],422)
        for url in ("ftp://example.com/","https://user:pass@example.com/","https://exa mple.com/","http://169.254.169.254/latest/","nonsense","https://example.com:99999/"): self.assertEqual(self.on(url)[0],422,url)
        self.answer[0]=200
        with override_settings(HOSTED=True): self.assertEqual(self.on()[0],422)
        SiteConfiguration.objects.update(private_webhooks=False)
        self.assertEqual(self.on()[0],422)
        for url in ("https://127.0.0.1/","https://10.0.0.1/","https://[::1]/","https://[::ffff:127.0.0.1]/"): self.assertIn("private network",self.on(url)[1]["error"])
        self.assertEqual((Webhook.objects.count(),len(self.got)),(0,1))
    def test_by_hand(self):
        from .models import Webhook
        url=f"/spaces/{self.space.pk}/webhooks/"
        for user,status in ((self.mate,403),(self.outsider,404)):
            self.client.force_login(user)
            self.assertEqual(self.client.post(url,{"url":self.address}).status_code,status)
        self.client.force_login(self.user)
        page=self.client.post(url,{"url":self.address})
        hook=Webhook.objects.get()
        self.assertContains(page,hook.secret)
        self.assertNotContains(self.client.get(f"/spaces/{self.space.pk}/integrations/"),hook.secret)
        self.client.post(url,{"test":hook.pk})
        self.client.post(self.base+"knowledge/new/",{"title":"Plan","body":"x"})
        self.assertEqual(self.types()[:2],["ping","page.created"])
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(f"/spaces/{self.rival.pk}/webhooks/",{"remove":hook.pk}).status_code,404)
        self.client.force_login(self.user)
        self.client.post(url,{"remove":hook.pk})
        self.assertFalse(Webhook.objects.exists())

class LetterTests(TestCase):
    """What is read from an email, without a mail server."""
    def letter(self,**more):
        from email.message import EmailMessage
        from .letters import read
        made=EmailMessage()
        body,html,files=more.pop("body","Hello"),more.pop("html",None),more.pop("files",())
        for name,value in {"From":"Ana Cole <ana@example.com>","To":"help@lab.test","Subject":"Hi",**{k.replace("_","-"):v for k,v in more.items()}}.items(): made[name]=value
        made.set_content(body)
        if html: made.add_alternative(html,subtype="html")
        for name,data in files: made.add_attachment(data,maintype="application",subtype="octet-stream",filename=name)
        return read(made.as_bytes())
    def test_only_what_is_new_in_an_answer(self):
        from .letters import MARKER, newest
        old=f"> {MARKER}\n>\n> Try 4711.\n"
        for text,wanted in ((f"Works!\n\nOn Tue, Jan 5, 2027 at 10:15 AM Support <\nhelp@lab.test> wrote:\n\n{old}","Works!"),
            (f"Danke, geht.\n\nAm 05.01.27 um 10:15 schrieb Support:\n{old}","Danke, geht."),
            (f"Done.\n\n________________________________\nFrom: Support <help@lab.test>\nSent: Tuesday\nTo: Ana\nSubject: Re: Gate\n\n{MARKER}\n\nTry 4711.","Done."),
            (f"On Tue, Jan 5, 2027 at 10:15 AM Support <help@lab.test> wrote:\n{old}\nBelow it is.","On Tue, Jan 5, 2027 at 10:15 AM Support <help@lab.test> wrote:\n\nBelow it is."),
            ("I need two things:\n- a code\nFrom: the gate","I need two things:\n- a code\nFrom: the gate"),
            (f"These are my dates:\n\nOn Tue, Jan 5, 2027 at 10:15 AM Support <help@lab.test> wrote:\n{old}","These are my dates:")):
            with self.subTest(wanted=wanted): self.assertEqual(newest(text),wanted)
    def test_html_files_and_odd_messages(self):
        from .letters import read
        letter=self.letter(body="",html="<style>p{}</style><p>Still&nbsp;<b>broken</b></p><p>Thanks<br>Ana</p><script>x()</script>",files=[("map.pdf",b"pdf")])
        self.assertEqual((letter.text,letter.files),("Still broken\n\nThanks\nAna",[("map.pdf",b"pdf")]))
        odd=read(b"From: zed@example.com\r\nSubject: =?utf-99?q?abc?=\r\nContent-Type: text/plain; charset=nonsense\r\n\r\nhi \x00\xff there")
        self.assertNotIn("\x00",odd.text)
        self.assertTrue(odd.text.startswith("hi") and odd.id.endswith("@no-id>"))
        self.assertEqual(read(b"").sender,"")
        alone=read(b"From: a@example.com\r\nContent-Type: application/pdf; name=scan.pdf\r\nContent-Transfer-Encoding: base64\r\n\r\ncGRm")
        self.assertEqual(alone.files,[("scan.pdf",b"pdf")])
    def test_machines_are_recognized(self):
        self.assertFalse(self.letter(Auto_Submitted="no").automatic)
        for more in ({"Auto_Submitted":"auto-replied"},{"Precedence":"bulk"},{"List_Id":"<news>"},{"From":"MAILER-DAEMON@example.com"},{"Return_Path":"<>"}):
            with self.subTest(more=more): self.assertTrue(self.letter(**more).automatic)
        self.assertEqual(self.letter(From="Site <no-reply@site.example>",Reply_To="Pat <pat@example.com>").sender,"pat@example.com")

class FakeInbox:
    """As much of an IMAP connection as mail.py uses, over a list of messages."""
    def __init__(self): self.letters,self.validity,self.asked=[],7,[]
    def response(self,name): return name,[str({"UIDVALIDITY":self.validity,"UIDNEXT":len(self.letters)+1}[name]).encode()]
    def uid(self,command,*what):
        self.asked.append((command,*what))
        if command=="SEARCH":
            first=int(what[1].split(":")[0]) if what[0]=="UID" else 1
            return "OK",[" ".join(str(n) for n in range(1,len(self.letters)+1) if n>=first or n==len(self.letters)).encode()]
        raw=self.letters[int(what[0])-1]
        return "OK",[(b"1 (UID 1 RFC822.SIZE %d BODY[]<0> {%d}"%(len(raw),len(raw)),raw),b")"]
class FakeServer:
    def __init__(self): self.sent,self.answer=[],None
    def send_message(self,note,sender,to):
        if self.answer: raise self.answer
        self.sent.append(note)

class MailTests(HelpDeskBase):
    def setUp(self):
        from unittest import mock
        from . import mail
        super().setUp()
        self.mail=mail
        self.inbox,self.server=FakeInbox(),FakeServer()
        for name,value in (("reader",lambda box:self.inbox),("sender",lambda box:self.server),("close",lambda server:None)):
            patch=mock.patch.object(mail,name,value)
            patch.start()
            self.addCleanup(patch.stop)
        self.form={**self.form,"priority":"normal"}
        self.setting={"address":"help@lab.test","provider":"gmail","password":"abcd efgh ijkl mnop","tell_solved":"on"}
        self.url=self.base+"email/"
        self.client.force_login(self.agent)
    def on(self,**more):
        self.client.force_login(self.agent)
        self.assertRedirects(self.client.post(self.url,{**self.setting,**more}),self.url)
        return self.mail.Mailbox.objects.get()
    def arrive(self,body="It blinks red.",files=(),check=True,**headers):
        from email.message import EmailMessage
        note=EmailMessage()
        for name,value in {"From":"Ana Cole <ana@example.com>","To":"help@lab.test","Subject":"Gate code","Message-ID":f"<{len(self.inbox.letters)}@example.com>",**{k.replace("_","-"):v for k,v in headers.items()}}.items(): note[name]=value
        note.set_content(body)
        for name,data in files: note.add_attachment(data,maintype="application",subtype="octet-stream",filename=name)
        self.inbox.letters.append(note.as_bytes())
        if check: self.check()
        return note["Message-ID"]
    def check(self):
        self.mail.Mailbox.objects.update(checked="2026-01-01T00:00Z",retry_at=None)
        self.mail.run()
    def reply(self,task,body="Try 4711.",how="reply"):
        self.client.force_login(self.agent)
        self.client.post(self.base+"comments/",{"task":task.pk,"body":body,"send":how})
    def test_a_conversation_by_email(self):
        self.inbox.letters.append(b"From: early@example.com\r\n\r\nHere before")
        box=self.on()
        self.assertEqual((box.last,box.site,box.username,box.smtp_host),(1,"http://testserver","help@lab.test","smtp.gmail.com"))
        self.assertNotIn("abcd",box.password)
        self.assertEqual(self.mail.unseal(box.password),"abcdefghijklmnop")
        first=self.arrive(files=[("map.pdf",b"pdf")],Subject="Re: Fwd: Gate code")
        task=Task.objects.get()
        self.assertEqual((task.title,task.customer,task.customer_email,task.description,task.files.get().name),("Gate code","Ana Cole","ana@example.com","It blinks red.","map.pdf"))
        hello=self.server.sent[0]
        self.assertEqual((hello["In-Reply-To"],hello["Reply-To"],hello["Auto-Submitted"]),(first,"help@lab.test","auto-replied"))
        self.assertIn(f"http://testserver/help/request/{task.track}/",hello.get_content())
        self.reply(task,how="wait")
        self.assertContains(self.client.get(f"{self.base}tasks/{task.pk}/"),"Email waiting")
        self.reply(task,"Between us","note")
        self.check()
        answer=self.server.sent[-1]
        self.assertEqual(len(self.server.sent),2)
        self.assertIn("Try 4711.",answer.get_content())
        self.assertEqual(answer["Subject"],f"Re: Gate code [{task.label}]")
        self.assertIsNone(answer["Auto-Submitted"])
        self.assertContains(self.client.get(f"{self.base}tasks/{task.pk}/"),"Emailed")
        self.arrive("Works!\n\n> "+self.mail.letters.MARKER+"\n> Try 4711.",Subject="Something else",In_Reply_To=answer["Message-ID"])
        task.refresh_from_db()
        said=task.comments.last()
        self.assertEqual((said.body,said.from_customer,said.post,task.waiting,Task.objects.count()),("Works!",True,"By email",None,1))
        self.client.post(f"{self.base}tasks/{task.pk}/fields/",{"status":"done"})
        self.check()
        self.assertIn("How did we do?",self.server.sent[-1].get_content())
        self.arrive("Not yet",Subject=f"AW: x [{task.label}]")
        task.refresh_from_db()
        self.assertEqual((task.status,task.comments.last().body),("todo","Not yet"))
        self.assertTrue(all(ask[2].startswith("(RFC822.SIZE BODY.PEEK") for ask in self.inbox.asked if ask[0]=="FETCH"))
    def test_a_number_alone_does_not_open_someone_elses_request(self):
        self.on()
        self.arrive()
        task=Task.objects.get()
        self.arrive("Let me in",From="eve@example.com",Subject=f"Re: [{task.label}]")
        self.assertEqual((Task.objects.count(),task.comments.count()),(2,0))
        # Someone the customer passed the message on to is named.
        self.arrive("I can help",From="kim@example.com",In_Reply_To=self.server.sent[0]["Message-ID"])
        self.assertEqual(task.comments.get().body,"From kim@example.com:\n\nI can help")
    def test_machines_repeats_and_floods(self):
        from django.utils import timezone
        from .models import Notification
        self.on()
        self.arrive(Auto_Submitted="auto-replied")
        self.arrive(From="help@lab.test")
        self.arrive(Message_ID="<same@example.com>")
        self.arrive(Message_ID="<same@example.com>")
        self.assertEqual(Task.objects.count(),1)
        for n in range(12): self.arrive(Subject=f"Again {n}",check=False)
        self.check()
        self.assertEqual((Task.objects.count(),self.mail.Mailbox.objects.get().last),(10,16))
        # Only a few confirmations for one address.
        self.assertEqual(len(self.server.sent),3)
        self.assertTrue(Notification.objects.filter(text__contains="ana@example.com sent more than").exists())
        Task.objects.update(created=timezone.now())
        for n in range(35): self.arrive(From=f"p{n}@example.com",check=False)
        self.check(); self.check(); self.check()
        self.assertEqual(Task.objects.count(),40)
        Task.objects.update(created="2026-01-01T00:00Z")
        self.check()
        self.assertEqual(Task.objects.count(),45)
    def test_a_shared_mailbox_takes_only_its_own_address(self):
        self.on(address="greg+help@lab.test",username="greg@lab.test")
        self.arrive(To="greg@lab.test")
        self.assertFalse(Task.objects.exists())
        self.arrive(To="Help <GREG+help@lab.test>",From="greg@lab.test")
        self.assertEqual(Task.objects.get().customer_email,"greg@lab.test")
    def test_a_strange_message_does_not_stop_the_rest(self):
        from unittest import mock
        self.on()
        self.arrive(check=False)
        self.arrive(Subject="Fine",check=False)
        real=self.mail.letters.read
        with mock.patch.object(self.mail.letters,"read",side_effect=lambda raw,whole:real(raw,whole) if b"Fine" in raw else 1/0), self.assertLogs("workspace.mail","ERROR"): self.check()
        self.assertEqual(Task.objects.get().title,"Fine")
        self.assertTrue(self.agent.notifications.filter(text__contains="couldn't be read").exists())
    def test_refused_and_returned_mail(self):
        import smtplib
        self.on()
        self.arrive()
        task=Task.objects.get()
        self.server.answer=smtplib.SMTPRecipientsRefused({"ana@example.com":(451,b"Try again later")})
        self.reply(task)
        self.check()
        mail=self.mail.Mail.objects.get(kind="reply")
        self.assertEqual((mail.sent,mail.ended,mail.tries),(None,False,1))
        self.server.answer=smtplib.SMTPRecipientsRefused({"ana@example.com":(550,b"No such user")})
        self.mail.Mail.objects.update(retry_at=None)
        self.check()
        mail.refresh_from_db()
        self.assertTrue(mail.ended)
        self.assertIn("did not reach ana@example.com. The mail server said: No such user",task.comments.last().body)
        self.assertFalse(task.comments.last().public)
        self.assertContains(self.client.get(f"{self.base}tasks/{task.pk}/"),"Email not delivered")
        # Out of its daily limit: later, not lost.
        self.server.answer=smtplib.SMTPDataError(550,b"5.4.5 Daily user sending limit exceeded")
        self.reply(task,"Second")
        self.check()
        second=self.mail.Mail.objects.get(comment__body="Second")
        self.assertFalse(second.ended)
        self.server.answer=None
        self.mail.Mail.objects.update(retry_at=None)
        self.check()
        second.refresh_from_db()
        self.assertTrue(second.sent)
        report=lambda action:f"Action: {action}\n\nMessage-ID: {second.message_id}"
        self.arrive(report("delayed"),From="MAILER-DAEMON@example.com")
        second.refresh_from_db()
        self.assertFalse(second.ended)
        self.arrive(report("failed"),From="MAILER-DAEMON@example.com")
        self.assertIn("The reply “Second” did not reach",task.comments.last().body)
        self.assertEqual(Task.objects.count(),1)
    def test_a_mailbox_that_stops_working(self):
        from unittest import mock
        self.on()
        def broken(box): raise self.mail.Trouble("imap.gmail.com didn't answer in time.")
        with mock.patch.object(self.mail,"reader",broken):
            for _ in range(3): self.check()
            box=self.mail.Mailbox.objects.get()
            self.assertEqual((box.failures,box.busy,box.problem),(3,None,"imap.gmail.com didn't answer in time."))
            self.assertEqual(self.agent.notifications.filter(text__contains="isn't working").count(),1)
            self.assertContains(self.client.get(self.base),"Email isn't working")
            self.mail.run()
            self.assertEqual(self.mail.Mailbox.objects.get().failures,3)
        self.check()
        self.assertEqual(self.mail.Mailbox.objects.get().problem,"")
    def test_a_folder_that_is_numbered_anew(self):
        self.on()
        self.arrive()
        self.inbox.validity=8
        self.arrive(Subject="Second",From="bo@example.com")
        self.assertEqual(sorted(Task.objects.values_list("title",flat=True)),["Gate code","Second"])
    def test_the_form_confirms_without_repeating_anything(self):
        self.on()
        _,task=self.send(title="Buy at spam.example",customer="Cheap pills")
        self.assertContains(self.client.get(f"/help/request/{task.track}/"),'data-mail="/mail/run/"')
        self.assertEqual(self.client.post("/mail/run/").status_code,204)
        note=self.server.sent[0]
        self.assertEqual((note["To"],note["Subject"]),("pat@example.com",f"We have your request [{task.label}]"))
        self.assertNotIn("spam",note.as_string())
        self.assertNotIn("pills",note.as_string())
    def test_settings_are_guarded(self):
        from unittest import mock
        box=self.on()
        change=lambda **more:self.client.post(self.url,{**self.setting,"password":"",**more})
        self.assertRedirects(change(tell_solved=""),self.url)
        self.assertEqual(self.mail.Mailbox.objects.get().password,box.password)
        self.assertContains(change(provider="other",smtp_host="evil.example.com",imap_host="imap.gmail.com"),"Type the password again")
        self.assertContains(change(provider="other",password="x",smtp_host="evil.example.com/x",imap_host="b"),"Type only the server")
        self.assertNotContains(self.client.get(self.url),box.password)
        def broken(box): raise self.mail.Trouble("No.")
        with mock.patch.object(self.mail,"sender",broken): self.assertContains(change(address="new@lab.test",password="y"),"No.")
        self.assertEqual(self.mail.Mailbox.objects.get().address,"help@lab.test")
        self.client.force_login(self.viewer)
        for address in (self.url,self.url+"check/"): self.assertEqual(self.client.post(address,self.setting).status_code,403)
        member=get_user_model().objects.create_user("member")
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.client.force_login(member)
        self.assertEqual((self.client.get(self.url).status_code,self.client.post(self.url+"check/").status_code),(404,404))
        self.client.force_login(self.agent)
        self.client.post(self.url,{"off":"1"})
        self.assertFalse(self.mail.Mailbox.objects.exists())
    def test_only_where_it_belongs(self):
        from unittest import mock
        from django.test import override_settings
        from . import mail
        self.on()
        self.arrive(check=False)
        with override_settings(HOSTED=True), mock.patch.dict("os.environ",{"VERCEL_ENV":"preview"}): self.check()
        self.assertFalse(Task.objects.exists())
        Project.objects.update(archived="2026-01-01T00:00Z")
        self.check()
        self.assertFalse(Task.objects.exists())
        Project.objects.update(archived=None)
        mail.Mailbox.objects.update(busy="2099-01-01T00:00Z")
        self.check()
        self.assertFalse(Task.objects.exists())
        mail.Mailbox.objects.update(busy=None)
        self.check()
        self.assertEqual(Task.objects.count(),1)
    def test_a_connected_app_keeps_mail_moving(self):
        from .ecosystem import create_integration_token
        self.on()
        self.arrive(check=False)
        self.mail.Mailbox.objects.update(checked=None)
        _,raw=create_integration_token(self.space,"App",["tasks:read"],self.agent)
        self.client.logout()
        self.assertEqual(self.client.get("/api/v1/tasks/",HTTP_AUTHORIZATION="Bearer no").status_code,401)
        self.assertFalse(Task.objects.exists())
        self.client.get("/api/v1/tasks/",HTTP_AUTHORIZATION="Bearer "+raw)
        self.assertEqual(Task.objects.count(),1)

class MailServerTests(TestCase):
    def test_servers_must_be_public_and_on_mail_ports(self):
        from .mail import Trouble, find
        from .models import SiteConfiguration
        for host,port,what in (("127.0.0.1",465,"smtp"),("169.254.169.254",993,"imap"),("8.8.8.8",22,"imap"),("8.8.8.8",993,"smtp")):
            with self.subTest(host=host,port=port), self.assertRaises(Trouble): find(host,port,what)
        self.assertEqual(find("8.8.8.8",465,"smtp"),"8.8.8.8")
        SiteConfiguration.objects.update_or_create(pk=1,defaults={"private_webhooks":True})
        self.assertEqual(find("127.0.0.1",1465,"smtp"),"127.0.0.1")
        with self.assertRaises(Trouble): find("169.254.169.254",993,"imap")
    def test_passwords_survive_a_new_key_only_with_the_old_one(self):
        from django.test import override_settings
        from .mail import Trouble, seal, unseal
        with override_settings(SECRET_KEY="one"): kept=seal("geheim ü")
        with override_settings(SECRET_KEY="two",SECRET_KEY_FALLBACKS=["one"]): self.assertEqual(unseal(kept),"geheim ü")
        with override_settings(SECRET_KEY="two",SECRET_KEY_FALLBACKS=[]), self.assertRaises(Trouble): unseal(kept)

class SprintAPITests(APIWorkBase):
    def setUp(self):
        super().setUp()
        self.path=f"projects/{self.project.pk}/sprints/"
        self.plan={"name":"January","starts":"2027-01-04","ends":"2027-01-15"}
    def test_a_whole_sprint(self):
        status,made=self.call("post",self.path,{**self.plan,"goal":"Ship"})
        sprint=made["item"]
        self.assertEqual((status,sprint["state"],sprint["goal"],made["replayed"]),(201,"planned","Ship",False))
        again=self.call("post",self.path,self.plan)
        self.assertEqual((again[0],again[1]["item"]["id"],again[1]["replayed"]),(200,sprint["id"],True))
        following=self.call("post",self.path,{**self.plan,"name":"February"})[1]["item"]["id"]
        done=self.make(sprint_id=sprint["id"],points=3)[1]["item"]
        left=self.make(points=2)[1]["item"]
        self.assertEqual((done["sprint_id"],left["sprint_id"]),(sprint["id"],None))
        self.assertEqual(self.call("patch",f"tasks/{left['id']}/",{"sprint_id":int(sprint["id"])})[1]["item"]["sprint_id"],sprint["id"])
        sub=self.make(type="subtask",parent_id=left["id"])[1]["item"]
        self.assertEqual(sub["sprint_id"],sprint["id"])
        listed=lambda query:[t["id"] for t in self.call("get","tasks/?"+query)[1]["items"]]
        self.assertEqual(listed(f"sprint_id={sprint['id']}"),[done["id"],left["id"],sub["id"]])
        one=self.path+sprint["id"]+"/"
        started=self.call("patch",one,{"state":"active"})[1]["item"]
        self.assertEqual((started["state"],started["planned"]),("active",{"items":2,"points":5}))
        self.assertEqual(self.call("patch",one,{"state":"active"})[0],200)
        self.assertEqual(self.call("patch",self.path+following+"/",{"state":"active"})[0],409)
        self.call("patch",f"tasks/{done['id']}/",{"status":"done"})
        self.assertEqual(self.call("get",one)[1]["item"]["done"],{"items":1,"points":3})
        self.assertEqual(self.call("patch",one,{"state":"planned"})[0],409)
        closed=self.call("patch",one,{"state":"closed","next_sprint_id":following})[1]["item"]
        self.assertEqual((closed["state"],closed["total"],closed["done"]),("closed",{"items":2,"points":5},{"items":1,"points":3}))
        self.assertEqual(listed(f"sprint_id={following}"),[left["id"],sub["id"]])
        self.assertEqual(self.call("patch",one,{"state":"closed"})[0],200)
        self.assertEqual(self.call("patch",one,{"name":"Other"})[0],409)
        self.assertEqual(self.call("patch",f"tasks/{done['id']}/",{"sprint_id":None})[0],400)
        self.assertEqual(self.call("patch",f"tasks/{left['id']}/",{"sprint_id":sprint["id"]})[0],400)
        self.assertEqual([s["id"] for s in self.call("get",self.path+"?state=planned")[1]["items"]],[following])
        self.assertEqual(listed("sprint_id=none"),[])
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.base+"reports/"),"January")
    def test_wrong_calls_change_nothing(self):
        from .models import Sprint
        for body in ({**self.plan,"ends":"2027-01-01"},{**self.plan,"starts":"4 Jan"},{**self.plan,"starts":20270104},{**self.plan,"name":" "},{"name":"x"},{**self.plan,"state":"active"},{**self.plan,"goal":None},[],"x"):
            with self.subTest(body=body): self.assertEqual(self.call("post",self.path,body)[0],400)
        self.assertFalse(Sprint.objects.exists())
        one=self.path+self.call("post",self.path,self.plan)[1]["item"]["id"]+"/"
        for body in ({},{"state":"done"},{"next_sprint_id":None},{"state":"closed","next_sprint_id":999},{"ends":"2026-01-01"}):
            with self.subTest(body=body): self.assertEqual(self.call("patch",one,body)[0],400)
        epic=self.make(type="epic")[1]["item"]["id"]
        sprint=str(Sprint.objects.get().pk)
        self.assertEqual(self.call("patch",f"tasks/{epic}/",{"sprint_id":sprint})[0],400)
        for wrong in ("999","x",True): self.assertEqual(self.make(sprint_id=wrong)[0],400)
        for query in ("?after=x","?state=x"): self.assertEqual(self.call("get",self.path+query)[0],400)
        self.assertEqual(self.call("get","tasks/?sprint_id=x")[0],400)
    def test_limits(self):
        from .models import Sprint
        reader=self.connect("Reader","tasks:read")
        self.assertEqual(self.call("post",self.path,self.plan,reader)[0],401)
        other=Project.objects.create(space=Space.objects.create(name="Other"),name="Private")
        theirs=Sprint.objects.create(project=other,name="Secret",starts="2027-01-04",ends="2027-01-15")
        for method,path,body in (("get",f"projects/{other.pk}/sprints/",None),("post",f"projects/{other.pk}/sprints/",self.plan),("get",f"projects/{other.pk}/sprints/{theirs.pk}/",None),("patch",f"projects/{other.pk}/sprints/{theirs.pk}/",{"state":"active"}),("get",self.path+f"{theirs.pk}/",None),("patch",self.path+f"{theirs.pk}/",{"state":"active"})):
            with self.subTest(path=path): self.assertEqual(self.call(method,path,body)[0],404)
        self.assertEqual(self.make(sprint_id=str(theirs.pk))[0],400)
        self.assertEqual(self.call("get",f"tasks/?sprint_id={theirs.pk}")[1]["items"],[])
        desk=Project.objects.create(space=self.space,name="Desk",kind="desk")
        self.assertEqual(self.call("post",f"projects/{desk.pk}/sprints/",self.plan)[0],400)
        self.assertEqual(self.call("post","tasks/",{"project_id":desk.pk,"title":"x","sprint_id":None})[0],400)
        Project.objects.filter(pk=self.project.pk).update(archived="2026-01-01T00:00Z")
        self.assertEqual(self.call("post",self.path,self.plan)[0],403)

class APIDocsTests(APIWorkBase):
    def test_every_address_is_described(self):
        import re
        from app.urls import urlpatterns
        from .apidocs import GROUPS
        plain=lambda path:re.sub(r"[<{][^>}]*[>}]","*",path)
        wanted={"/"+plain(str(p.pattern)).removeprefix("api/v1/") for p in urlpatterns if str(p.pattern).startswith("api/v1/")}-{"/openapi.json"}
        self.assertEqual({plain(c["path"]) for _,_,calls in GROUPS for c in calls},wanted)
    def test_answers_match_the_description(self):
        """Each example is sent for real, and what comes back has exactly the described fields."""
        from .apidocs import GROUPS, SCHEMAS
        from .models import KnowledgePage, Sprint
        auth=self.connect("Docs","tasks:read","tasks:write","projects:write","knowledge:read","knowledge:write")
        sprint=Sprint.objects.create(project=self.project,name="Now",starts="2027-01-01",ends="2027-01-02",state="active")
        following=Sprint.objects.create(project=self.project,name="Next",starts="2027-01-03",ends="2027-01-04")
        task=Task.objects.create(project=self.project,title="One")
        self.call("post",f"tasks/{task.pk}/comments/",{"body":"x"},auth)
        page=KnowledgePage.objects.create(project=self.project,title="P")
        ids={"{project_id}":self.project.pk,"{task_id}":task.pk,"{sprint_id}":sprint.pk,"{page_id}":page.pk,"{provider}":"github"}
        own={"project_id":str(self.project.pk),"sprint_id":str(sprint.pk),"next_sprint_id":str(following.pk),"task_ids":[str(task.pk)]}
        def fits(schema,value,where):
            if "$ref" in schema: schema=SCHEMAS[schema["$ref"].rpartition("/")[2]]
            kinds=schema["type"] if isinstance(schema["type"],list) else [schema["type"]]
            name={str:"string",int:"integer",bool:"boolean",dict:"object",list:"array",type(None):"null"}[type(value)]
            self.assertIn(name,kinds,where)
            if "enum" in schema and value is not None: self.assertIn(value,schema["enum"],where)
            if name=="object" and "additionalProperties" not in schema:
                self.assertEqual(set(value),set(schema["properties"]),where)
                for key,inner in value.items(): fits(schema["properties"][key],inner,f"{where}.{key}")
            for inner in value if name=="array" else (): fits(schema["items"],inner,where)
        for _,_,calls in GROUPS:
            for c in calls:
                if c["path"] in ("/connect/token/",) or c["path"]=="/webhook/" and c["method"]=="PUT": continue
                path=c["path"][1:]
                for key,value in ids.items(): path=path.replace(key,str(value))
                where=c["method"]+" "+c["path"]
                with self.subTest(call=where):
                    if c["body"]:
                        self.assertLessEqual(set(c["needs"]),set(c["sends"]))
                        self.assertLessEqual(set(c["sends"]),set(c["body"]))
                    status,got=self.call(c["method"].lower(),path,{**c["sends"],**{k:v for k,v in own.items() if k in c["sends"]}} if c["sends"] else None,auth)
                    self.assertEqual(status,201 if c["made"] else 200,got)
                    self.assertEqual(set(got)-{"replayed"},set(c["answer"])-{"replayed"})
                    schema=c["returns"]
                    if isinstance(schema,list):
                        self.assertTrue(got["items"])
                        for item in got["items"]: fits(SCHEMAS[schema[0]],item,where)
                    else: fits(SCHEMAS[schema],got["item"],where)
                    for example in c["answer"].get("items",[c["answer"].get("item")]): fits(SCHEMAS[schema[0] if isinstance(schema,list) else schema],example,"example of "+where)
    def test_who_sees_it(self):
        self.assertEqual(self.client.get("/api/").status_code,302)
        found=self.client.get("/api/v1/openapi.json")
        self.assertEqual((found.json()["openapi"],found.json()["servers"][0]["url"]),("3.1.0","http://testserver/api/v1"))
        self.client.force_login(self.user)
        page=self.client.get("/api/")
        self.assertContains(page,"Change, start or complete a sprint")
        self.assertContains(self.client.get(f"/spaces/{self.space.pk}/integrations/"),"/api/")
