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
        self.assertEqual(self.client.post(f'/projects/{self.project.pk}/knowledge/{page.pk}/',{'title':'Runbook','body':'Human update','version':2}).status_code,302)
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
        self.assertContains(self.client.get(f'/projects/{task.project_id}/tasks/{task.pk}/'),'<input type="date" name="due" value="2027-01-05" id="id_due">',html=True)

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
    TITLE="MallardDesk – Projects, tasks and docs</title>"
    def test_title_says_what_the_app_does(self):
        user=get_user_model().objects.create_user("owner")
        page=self.client.get("/login/")
        self.assertContains(page,"<title>Sign in · "+self.TITLE)
        self.assertContains(page,"Your projects, tasks and docs, in one place.")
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
        self.assertEqual(find(f"#{self.mine.pk}"),[("Task","Mine")])
        self.assertEqual(find(""),[("Project","Infrastructure")])
        self.assertContains(self.client.get("/search/?q=<script>"),"&lt;script&gt;")
        self.client.logout()
        self.assertEqual(self.client.get("/search/?q=backup").status_code,302)

class AccountTests(TestCase):
    def test_details_and_password(self):
        user=get_user_model().objects.create_user("greg",password="Old-password-123!")
        self.client.force_login(user)
        self.client.post("/account/",{"first_name":"Greg","email":"greg@example.com","username":"root","is_superuser":"on"})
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
