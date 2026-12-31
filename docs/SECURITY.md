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
