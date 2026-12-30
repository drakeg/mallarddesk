"""Templates for new pages: a few that come with MallardDesk, and any page marked as one."""
from .models import KnowledgePage

BUILT_IN={
"meeting":("Meeting notes","""## Details

- **Date:**
- **People:**

## Agenda

1.

## Decisions

-

## Actions

- [ ]
"""),
"runbook":("Runbook","""What this is for, and when to use it.

## Before you start

- [ ] You have access to
- [ ] You have told

## Steps

1.
2.

## Check that it worked

## If it goes wrong

Undo it by

Ask for help from
"""),
"decision":("Decision","""**Status:** Proposed

## The question

## Options

| Option | For | Against |
| --- | --- | --- |
|  |  |  |

## Decision

## What follows from it
"""),
"project":("Project plan","""What this project delivers, and for whom.

## Goals

-

## Not included

-

## Milestones

| Milestone | Date | Done |
| --- | --- | --- |
|  |  |  |

## Risks

-
"""),
}

def pages(project):
    return KnowledgePage.objects.filter(template=True,archived__isnull=True,project__space=project.space_id,project__archived__isnull=True)

def choices(project):
    """(key, name) of every template a new page in this project can start from."""
    return [(key,name) for key,(name,_) in BUILT_IN.items()]+[(str(pk),title) for pk,title in pages(project).order_by("title","pk").values_list("pk","title")]

def text(project,key):
    if key in BUILT_IN: return BUILT_IN[key][1]
    page=pages(project).filter(pk=key).first() if key.isascii() and key.isdecimal() and len(key)<19 else None
    return page.body if page else ""
