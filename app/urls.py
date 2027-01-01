from django.contrib import admin
from django.contrib.auth import views as auth
from django.urls import path
from workspace import views
from workspace import desk, post, work
admin.site.enable_nav_sidebar=False
urlpatterns=[path("admin/",admin.site.urls),path("login/",post.SignIn.as_view(),name="login"),path("logout/",auth.LogoutView.as_view()),path("",views.home,name="home"),path("projects/<int:pk>/",views.board,name="board"),path("projects/<int:pk>/new/",views.edit,name="new"),path("projects/<int:pk>/tasks/<int:task_id>/",work.detail,name="edit"),path("projects/<int:pk>/tasks/<int:task_id>/move/",views.move,name="move")]

urlpatterns += [path("spaces/new/",views.space_create,name="space_create"),path("spaces/<int:pk>/",views.space_detail,name="space"),path("spaces/<int:pk>/projects/new/",views.project_create,name="project_create"),path("spaces/<int:pk>/members/add/",views.member_add,name="member_add"),path("spaces/<int:pk>/members/<int:member_id>/remove/",views.member_remove,name="member_remove")]
urlpatterns += [path("health/",views.health,name="health")]
urlpatterns += [path("setup/",views.setup,name="setup")]
urlpatterns += [path("settings/",views.configuration,name="configuration")]
from workspace.install import installation_diagnostics
urlpatterns += [path("installation/",installation_diagnostics,name="installation_diagnostics")]

from workspace import ecosystem
urlpatterns += [path("api/v1/projects/",ecosystem.projects_api), path("api/v1/tasks/",ecosystem.tasks_api), path("api/v1/tasks/<int:task_id>/",ecosystem.task_api), path("api/v1/tasks/<int:task_id>/references/<slug:provider>/",ecosystem.task_reference_api)]

from workspace import integration_admin
urlpatterns += [path("spaces/<int:space_id>/integrations/",integration_admin.credentials,name="integration_credentials"), path("spaces/<int:space_id>/integrations/<int:token_id>/revoke/",integration_admin.revoke,name="integration_revoke")]

from workspace import knowledge
urlpatterns += [path("projects/<int:pk>/knowledge/",knowledge.index,name="knowledge_index"),path("projects/<int:pk>/knowledge/new/",knowledge.edit,name="knowledge_new"),path("projects/<int:pk>/knowledge/preview/",knowledge.preview,name="knowledge_preview"),path("projects/<int:pk>/knowledge/links/",knowledge.link,name="knowledge_link"),path("projects/<int:pk>/knowledge/drafts/<int:draft_id>/discard/",knowledge.discard,name="knowledge_discard"),path("projects/<int:pk>/knowledge/<int:page_id>/template/",knowledge.template,name="knowledge_template")]
from workspace import files
urlpatterns += [path("projects/<int:pk>/knowledge/files/",files.add,name="knowledge_files"),path("projects/<int:pk>/knowledge/files/<int:file_id>/",files.show,name="knowledge_file"),path("projects/<int:pk>/knowledge/files/<int:file_id>/delete/",files.remove,name="knowledge_file_delete")]
urlpatterns += [path("projects/<int:pk>/knowledge/<int:page_id>/",knowledge.read,name="knowledge_page"),path("projects/<int:pk>/knowledge/<int:page_id>/edit/",knowledge.edit,name="knowledge_edit"),path("projects/<int:pk>/knowledge/<int:page_id>/archive/",knowledge.archive,name="knowledge_archive"),path("projects/<int:pk>/knowledge/<int:page_id>/versions/<int:version>/",knowledge.version,name="knowledge_version")]
urlpatterns += [path("api/v1/projects/<int:pk>/pages/",knowledge.api),path("api/v1/projects/<int:pk>/pages/<int:page_id>/",knowledge.api)]

from workspace import connect
urlpatterns += [path("connect/",connect.approve,name="connect"),path("api/v1/connect/token/",connect.token_api)]

from workspace import planning
urlpatterns += [path("projects/<int:pk>/planning/",planning.index,name="planning"),path("projects/<int:pk>/planning/new/",planning.create,name="sprint_create"),path("projects/<int:pk>/planning/tasks/<int:task_id>/",planning.assign,name="sprint_assign"),path("projects/<int:pk>/planning/<int:sprint_id>/",planning.transition,name="sprint_transition")]

from workspace import manage, search, team
urlpatterns += [path("spaces/<int:pk>/invite/",team.invite,name="invite"),path("spaces/<int:pk>/invite/<int:invitation_id>/cancel/",team.invite_cancel,name="invite_cancel"),path("spaces/<int:pk>/members/<int:member_id>/role/",team.member_role,name="member_role"),path("join/<str:token>/",team.join,name="join")]
urlpatterns += [path("projects/<int:pk>/settings/",manage.project_settings,name="project_settings"),path("projects/<int:pk>/archive/",manage.project_archive,name="project_archive"),path("spaces/<int:pk>/settings/",manage.space_settings,name="space_settings"),path("spaces/<int:pk>/archive/",manage.space_archive,name="space_archive")]
urlpatterns += [path("account/",manage.account,name="account"),path("search/",search.search,name="search")]

urlpatterns += [path("projects/<int:pk>/tasks/<int:task_id>/edit/",views.edit,name="task_form"),path("projects/<int:pk>/tasks/<int:task_id>/fields/",work.fields,name="task_fields"),path("projects/<int:pk>/tasks/<int:task_id>/links/",work.link,name="task_link")]
urlpatterns += [path("projects/<int:pk>/quick/",work.quick,name="quick"),path("projects/<int:pk>/comments/",work.comment,name="comment"),path("projects/<int:pk>/comments/<int:comment_id>/delete/",work.comment_delete,name="comment_delete"),path("projects/<int:pk>/help-desk/",desk.settings,name="desk_settings")]
urlpatterns += [path("notifications/",work.notifications,name="notifications"),path("notifications/<int:item_id>/",work.notification,name="notification")]
urlpatterns += [path("help/<str:code>/",desk.portal,name="help"),path("help/request/<str:code>/",desk.track,name="help_track")]
urlpatterns += [path("help/<str:code>/articles/<int:page_id>/",desk.article,name="help_article"),path("help/<str:code>/files/<int:file_id>/",desk.article_file,name="help_file"),path("help/request/<str:code>/files/<int:file_id>/",desk.track_file,name="help_track_file")]

from workspace import columns, filters, reports
urlpatterns += [path("projects/<int:pk>/reports/",reports.index,name="reports"),path("projects/<int:pk>/columns/",columns.save,name="columns"),path("projects/<int:pk>/filters/",filters.save,name="filters"),path("projects/<int:pk>/replies/",desk.replies,name="replies"),path("projects/<int:pk>/knowledge/<int:page_id>/public/",knowledge.publish,name="knowledge_public")]

from workspace import custom, webhooks
urlpatterns += [path("projects/<int:pk>/fields/",custom.save,name="custom_fields"),path("spaces/<int:space_id>/webhooks/",webhooks.change,name="webhooks")]
urlpatterns += [path("api/v1/webhook/",webhooks.api),path("api/v1/tasks/<int:task_id>/comments/",ecosystem.comments_api)]

from workspace import apidocs, mail
urlpatterns += [path("projects/<int:pk>/email/",mail.mailbox,name="mailbox"),path("projects/<int:pk>/email/check/",mail.check,name="mail_check"),path("mail/run/",mail.run_now,name="mail_run")]
urlpatterns += [path("api/v1/projects/<int:pk>/sprints/",planning.sprints_api),path("api/v1/projects/<int:pk>/sprints/<int:sprint_id>/",planning.sprint_api)]
urlpatterns += [path("api/",apidocs.page,name="api_docs"),path("api/v1/openapi.json",apidocs.document,name="openapi")]

urlpatterns += [path("settings/email/",post.setup,name="site_email"),path("email/stop/<str:code>/",post.stop,name="mail_stop")]
urlpatterns += [path("password/forgot/",post.forgot,name="password_forgot"),path("password/sent/",post.sent,name="password_sent"),path("password/<uidb64>/<token>/",post.NewPassword.as_view(),name="password_new")]

from workspace import backup, export
urlpatterns += [path("spaces/<int:pk>/backup/",backup.download,name="backup"),path("restore/",backup.restore,name="restore")]
urlpatterns += [path("projects/<int:pk>/export/tasks/",export.tasks,name="export_tasks"),path("projects/<int:pk>/export/pages/",export.pages,name="export_pages")]
urlpatterns += [path("api/v1/members/",ecosystem.members_api)]
