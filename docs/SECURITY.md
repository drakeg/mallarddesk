# Security

Current controls: Django authentication, CSRF middleware, project membership scoping and role checks on task writes. Initial tests cover cross-workspace read denial and viewer write denial. These are not a comprehensive security audit.

Markdown: pages and task descriptions are rendered on the server with raw HTML turned off, so tags are shown as text, and links with script or HTML data addresses are not made. References resolve only inside the page's own project, so they can't reveal a title from elsewhere. Images in a page load from the address its author gave, which lets that site see a reader's IP address.

Files: a file is served only to members of its workspace, and before its page is published only to the person who added it. PNG, JPEG, GIF and WebP open in the browser, recognized by their own first bytes; everything else, SVG and HTML included, is always a download. Every file is sent with nosniff and a sandboxing content policy. Files are not scanned for malware. Mermaid is served from this site, not a third party, and runs in its strict mode.

Help desk: the request form and each request's page are public addresses protected by a random code. Anyone with a request's link can read that conversation and answer, so treat it like a password. These pages show only the request, public replies and the desk's name, as plain text: no internal notes, usernames, other requests or links into the app. New requests and replies are limited per hour, and a hidden field stops simple form-filling programs. Turning the form off ends its link for good.

Threat model: cross-tenant ID guessing, privilege escalation, CSRF, stored XSS, malicious attachments, leaked credentials, webhook forgery, search leakage and backup exposure. Test each relevant boundary as features ship. Never trust client-side permission checks. Keep secrets out of Git and logs. Restrict global administration to operators; tenant administrators receive scoped capabilities only.

Report vulnerabilities privately to the repository owner rather than publishing exploit details. Production security gate: dependency review, secure deployment settings, rate limits, audit logs, attachment validation, restore verification and negative authorization tests.

Help center: only pages marked public are shown, through the help desk's link, and only while that link is on. Their files are served there too. Links to other pages work only when those are public, and task numbers stay plain text. Integration tokens can edit a public page but can't make a page public.

Files on requests: customers reach only the files they sent and those sent to them, through their private link; files on internal notes stay with the team. Only PNG, JPEG, GIF and WebP open in the browser. Anything else is a download. Customers are limited to 4 MB a message, 25 MB an hour and 100 MB in total per workspace.

Webhooks: only owners, admins and connected apps can set an address. It must be HTTPS and every IP address behind its name must be public; the connection goes to the address that was checked, so the name can't be pointed elsewhere in between. Redirects aren't followed and nothing of the answer is shown beyond its status code. A self-hosted operator can allow the server's own network under Settings; link-local addresses, where cloud servers keep credentials, stay blocked, and the hosted site ignores the setting. Messages hold IDs and statuses, not titles, text or customer details. The signing secret has to be stored as it is, because it signs each message, so anyone who can read the database can read it; it can't be used to sign in or call the API.

Ratings: whoever has a request's private link can rate it, once it is resolved, at most five changes an hour.

Own fields: customers see only fields marked for the request form, and their own answers to them.

Email: only owners and admins of a workspace can set up a mailbox, and only on a help desk. Connections are always encrypted with a checked certificate, go to public addresses on the usual mail ports only, and use the address that was checked, as with webhooks. A self-hosted operator can allow the server's own network under Settings. The mailbox password is encrypted with a key made from SECRET_KEY, is never shown again, and has to be typed again when the server or user name changes, so nobody can have it sent to a server of their own. Whoever has both the database and SECRET_KEY can read it. Use an app password, which can be withdrawn by itself.

A sender's address in an email can be made up, so it opens nothing: replies always go to the address on the request, and no email shows earlier messages. An answer is matched by the random ID of the message it answers, or by its number when it also comes from the request's own address. An answer from any other address names that address. The confirmation for the request form repeats nothing that was typed there, and one address gets at most three confirmations an hour. One sender can open ten requests an hour, and a help desk takes forty; more wait in the mailbox. Bounces, automatic answers and newsletters never become requests. Files from email have the same limits as files from the form and are not scanned for malware; only the provider's own filter has seen them.

`/mail/run/` is open to anyone: it only does what is due, at most every two minutes for each mailbox, and answers nothing. Previews of a hosted site never send or read mail, because they may hold a copy of the live data.

Email to people: only a site administrator can set up the mailbox, with the same rules for servers and the saved password as above. Emails hold the notification's one line and a link, never the text of a comment. The link to stop them works without signing in, only turns emails off, and takes a click, because mail programs open links by themselves.

Forgotten passwords: the answer is the same whether or not there is an account, and the mail server is contacted in both cases so that it takes about as long. One account gets at most three links an hour and the site sends sixty. The link is made when the email is sent, isn't stored, works once within two hours, and leads to the site's saved address, not to one from the request. A new password signs out all other devices. Because links go to the account's email address, changing that address takes the password.

Backups: owners and admins can download one of their own workspace. It holds customers' details and the private codes of request pages, but no passwords, tokens or email addresses of members; to match people it has a hash of user name and address, which someone who already knows both can confirm. Restoring is for site administrators, because a file says who wrote what. Everything in it is checked as it arrives, a file's type is taken from its own bytes, and nobody sees the workspace until all of it is there. In CSV exports, text that a spreadsheet program would run as a formula is made harmless.
