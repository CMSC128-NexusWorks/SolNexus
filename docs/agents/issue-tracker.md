# Issue tracker: Jira (SNX)

Issues and specs live in Jira project **SNX** on the team's Atlassian site. Use the Atlassian connector tools. GitHub Issues are not used; GitHub holds only code and PRs.

## Conventions

- **Site:** call `getAccessibleAtlassianResources` once and reuse its `cloudId`.
- **Create:** `createJiraIssue` with `projectKey: SNX`.
  - **Summary:** starts with an area tag: `[FRONTEND]`, `[DATA]`, `[INTEGRATION]`, `[QA]`, `[DOCS]` or `[CORE]`.
  - **Type:** Epic, Story, Task or Subtask.
  - **Parent:** the matching epic: SNX-16 (Phase 1 lead workflow), SNX-17 (Google Workspace ingestion), SNX-18 (Phase 2: LLM, S3 and gold) or SNX-19 (Phase 1 acceptance and QA).
  - **Labels:** area (`FRONTEND`, `DATA`…), priority (`P1`, `P2`), `solnexus-delivery-2026`, and `phase-2` when relevant.
  - **Description:** Why / Scope (checklist) / Acceptance criteria.
- **Read:** `getJiraIssue` (`view: evidence` for parent and links); `listJiraIssueComments` for the thread.
- **List:** `searchJiraIssuesUsingJql`, e.g. `project = SNX AND statusCategory != Done`.
- **Sub-issue:** a Subtask with `parent`. Always cite it parent first (`SNX-31 → SNX-54`), because subtasks don't get their own board card.
- **Comment:** `addOrEditJiraIssueComment`.
- **Labels:** `editJiraIssue`, `labels` field.
- **Status:** `transitionJiraIssue` with `transitionName`: To Do → In Progress → In Review → Done.
- **Start work:** assign the ticket to the developer doing it, then move it to In Progress. Every branch, commit and PR names its ticket (`AGENTS.md`).
- **Finish:** comment with the PR link and what is still open, then move it to Done. A spike stays open until its GO/NO-GO is recorded.
- **Data:** synthetic data only in ticket text: no real client rows, no secrets.

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

## When a skill says "publish to the issue tracker"

Create an SNX issue following the conventions above.

## When a skill says "fetch the relevant ticket"

`getJiraIssue` with the SNX key.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map:** a Story labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body.
- **Child ticket:** a Subtask of the map, labelled `wayfinder:<type>` (`research`, `prototype`, `grilling` or `task`).
- **Blocking:** a Jira "is blocked by" issue link (find the operation with `discover`). Fallback: a `Blocked by: SNX-n` line at the top of the description.
- **Frontier query:** JQL for the map's open subtasks; drop any that are assigned or have an open blocker. The first in map order wins.
- **Claim:** assign yourself and move to In Progress.
- **Resolve:** comment the answer, move to Done, and add a pointer to the map's Decisions-so-far.
