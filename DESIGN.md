# Design

Compact work-focused interface, restrained blue-gray navigation, square task cards, clear focus states, no decorative dashboard metrics. Rendered accessibility and mobile review pending.

## Interface contract
Prioritize dense, readable work surfaces over decorative dashboards. Use a persistent top bar, clear page hierarchy, compact board columns and contextual task details. Knowledge pages use a navigable tree and readable document width. Status color is supplemental to text. Use consistent spacing, typography, focus indicators and semantic controls. Avoid gradients, generic hero sections, gratuitous badges and excessive rounding. Support keyboard alternatives for drag/drop and reduced motion. Customer branding is configurable; developer attribution belongs in the footer. Review rendered desktop/mobile views and real workflows before claiming visual acceptance.

## Workbench redesign
Reference: https://igorsyrbu.github.io/openboard/ — compact board lanes and contextual work surfaces. Adapt to multi-user browser workflows rather than copying macOS assets. Use charcoal navigation, restrained evergreen action color, white content surfaces and system typography. Overview shows real workspace/task counts and recent tasks; workspace landing shows projects and team. Keep existing data and permissions. Browser screenshot and keyboard QA remain pending.

## Approved visual baseline
The Workbench design merged in PR #13 is the approved visual baseline. Preserve its existing palette, typography, navigation, spacing, component styling and overall layout. New functionality must reuse existing visual patterns. Do not introduce a redesign or global theme changes without explicit owner approval. Accessibility and functional fixes should be narrowly scoped and preserve the visual identity.

## Layout rules (owner asked for this fix, December 2026)
The palette and typography above stay. Every page has one heading with its main action beside it, then tabs for sibling pages (workspace: Projects, Connected apps; project: Tasks, Documentation). No loose links above headings. Panels hold lists edge to edge and pad everything else. Forms use the `form` class, with full-width fields and actions at the end. One green button per view; others are secondary. Phones use the same top bar. Check rendered desktop and phone views before merging.

## Navigation (owner asked for this, December 2026)
There is no side panel. The owner rejected the first one because it pushed content down the page; he is open to one that is done correctly, but it isn't needed across the app. If one is ever added, ask him first. The one place it could help is Documentation, for the page tree: beside the document, scrolling on its own, possible to hide, and a button on phones. One charcoal bar stays at the top, with Overview, a Workspaces menu that holds the projects, Search and an account menu. Menus open over the page and never push it down. A slim breadcrumb row sits below the bar on every page but Overview. On every page and screen size, the heading must be visible without scrolling.

## Work items and requests
One page serves both: what it is on the left (description, subtasks, conversation, history), details on the right. A field in the side panel saves itself. Types have a colored icon with a name for screen readers. In a request, a note only the team sees is yellow and the customer's words are blue; "Reply to customer" is the only green button. Every drag action has a menu that does the same.

## Documentation pages
A page uses the same two columns as a task: the document and its versions on the left; the page tree, linked tasks and "Linked from" on the right, stacked below on phones. The page title is an h2 and headings in the text start at h3. A red dashed link means the page doesn't exist yet.

## Sign-in and setup pages (owner asked for this redesign, December 2026)
Signed-out pages are one centered card on the top bar's charcoal, under the name and one line saying what MallardDesk does. No split screens or sample content: the owner rejected both. The whole sign-in form must be visible without scrolling, including in short or zoomed windows. They use the workbench palette and typography.

## Reports
Charts are drawn on the server as SVG: green for what is done or left, gray for the plan or what came in, a dashed gray line for an even pace. Values are written on bars, each chart has a sentence that says what it means, and "Show as a table" holds the same numbers. No decorative charts on Overview.

## A project's own fields and ratings
Own fields sit under the built-in ones in Details and save themselves the same way. A long name wraps in the label column. Ratings are two words, Good and Not good, in green and red with the words always written out. Customers see the question on their request's page only once it is resolved, above the box that opens the request again.

## Email and the API page
Whether a reply was emailed stands in the gray line above it, in words; only "Email not delivered" is red. The mailbox and when it was last checked are one quiet line above the queues. The API page is one column of panels with a row for each call that opens in place: words and tables on the left, examples on the right, stacked on phones. It has no side panel.

## Email and backup pages
Email settings for the site follow the help desk's mailbox page. Long jobs such as a backup say how far they are in one gray line under their button, and in red only when they failed. Choices of one among few, such as which emails to get, are radio buttons with full sentences.
