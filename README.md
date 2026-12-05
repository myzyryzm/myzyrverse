# Myzyrverse

**A multi-agent research + synthesis pipeline with an automated critic and a human review loop.**

Four research agents work in parallel. Synthesis agents turn the research you approved into an outline, a chapter, an arc plan or a lore document. A critic agent rejects drafts that break tone or canon and sends them back to the writer. A human gate sits between every stage, so nothing becomes canon until you have read it, edited it and said yes. Every committed run is a ledger that replays into the shared canon, so the loop feeds itself.

The use: a historical-fantasy saga set around 1160 BCE, during the Late Bronze Age collapse. It is an alternate history in which the harem conspiracy against Ramesses III succeeds. The agents are cast for that world (an Antiquarian for Bronze Age grounding, a Historian for analogues, a Mythographer for myth, a Psychologist for character), but the loop itself is generic.

## The loop

```mermaid
flowchart TD
    Brief(["Brief + your notes"]) --> M

    Canon[("Canon on disk, read fresh at every step<br/>lore/prehistory/*.md, seed canon, humans only<br/>present lore, replayed from committed ledgers<br/>lore/sources/, your notes, PDFs, articles")]
    Canon -.-> M

    M{{"Maestro<br/>deterministic router, no LLM"}}

    subgraph Research["1 · Research, four agents in parallel"]
        direction LR
        A["Antiquarian<br/>Bronze Age grounding"]
        H["Historian<br/>analogues from any era"]
        My["Mythographer<br/>analogues from myth and fiction"]
        Ps["Psychologist<br/>wants, fears, friction"]
    end
    M --> A & H & My & Ps --> J["Join<br/>background · proposals · numbered sources"]
    J --> G1

    G1[/"GATE 1 · Research review<br/>accept, maybe or reject each proposal; write your notes"/]

    subgraph Synthesis["2 · Synthesis"]
        direction LR
        W["Weaver<br/>beat sheet"]
        AM["Arcmaster<br/>arc plan"]
        LM["Loremaster<br/>lore document"]
    end
    G1 -- "chapter" --> W
    G1 -- "arc plan" --> AM
    G1 -- "lore" --> LM
    W --> G2
    AM --> G2
    LM --> G2

    G2[/"GATE 2 · Outline review<br/>edit the beats, plan or document; Regenerate with notes"/]

    subgraph Draft["3 · Prose + critic loop, chapter runs"]
        Wr["Writer<br/>drafts the chapter"]
        C{"Grand Critic<br/>tone · canon · rules"}
        Wr --> C
        C -- "FAILED, revisions left<br/>(MAX_REVISIONS, default 3)" --> Wr
    end
    G2 -- "chapter" --> Wr
    C -- "PASSED, or out of revisions" --> G3

    G3[/"GATE 3 · Final prose review<br/>edit the chapter, or Force rewrite with notes"/]

    Ar["Archivist<br/>proposes lore changes, answers, new questions, sub-events"]
    G1 -- "research run" --> Ar
    G2 -- "arc plan / lore" --> Ar
    G3 --> Ar
    Ar --> G4[/"GATE 4 · Lore ledger review<br/>accept, edit, reject or add entries"/]
    G4 --> Co["Commit<br/>ledger.json written to runs/"]
    Co -. "replayed into present lore" .-> Canon
```

How to read it:

- **Slanted boxes are human gates.** The graph is compiled with `interrupt_before` on all four, so the run pauses, the paused output appears in the UI for editing, and nothing moves until you resume. A paused run survives a server restart.
- **The Maestro is not an LLM.** Every node returns to it. It reads the state and picks the next node, so the path above is what emerges from those decisions, not a hard-coded sequence. Run types take different routes through the same graph (see [Run types](#run-types)).
- **The critic loop is automatic, the human loop is not.** A failed draft goes back to the writer with the critique up to `MAX_REVISIONS` times, then escalates to you at Gate 3. At any gate you can Regenerate (or Force rewrite) that step with notes, which is the manual version of the same loop.
- **You outrank canon.** Every agent is told the order: your notes, then your brief, then canon, then real history. What a brief states is settled for that run even where it changes canon; agents build on it and name the canon it makes stale instead of arguing it back.
- **Canon stays put unless you say otherwise.** By default a run only adds to canon. When a lore run's brief or your notes order a change ("move the drought to Troy, remove references to Greater Arabia"), the run proposes replacing or removing exactly the entries that change touches, and you review each one as was → becomes before commit (see [Changing existing lore](#changing-existing-lore)).
- **Your notes outrank everything.** Notes written at Gate 1 are editable at every later gate and are placed above every later agent's task as the highest-priority input. Rejected proposals are removed from everything later agents see.
- **Commit closes the loop.** Present lore is never one file. It is rebuilt by replaying committed ledgers in order, like replaying git commits, and it is read fresh at the start of every node. Revert a run and its lore, answers, questions and prose all drop out together.

Every LLM call goes through the Claude Agent SDK, which drives your local `claude` CLI, so usage bills to your Claude Code subscription, not an API key.

## Run it

```bash
# once
python -m venv .venv && .venv/bin/pip install -r requirements.txt
cd frontend && npm install && npm run build && cd ..

# serve UI + API on http://localhost:8000
.venv/bin/uvicorn backend.app:app

# try the whole flow with canned output and zero Claude usage, in a scratch folder
FAKE_LLM=1 MYZYRVERSE_WORKSPACE=/tmp/myzyr-sandbox .venv/bin/uvicorn backend.app:app

# real Claude, placeholder images (no image spend)
FAKE_IMAGES=1 .venv/bin/uvicorn backend.app:app

# frontend dev with hot reload (proxies /api to :8000)
cd frontend && npm run dev     # http://localhost:5173

# tests (always fake LLM, temp dirs)
.venv/bin/python -m pytest
```

You must be logged in to Claude Code (`claude` works in your terminal). The runner removes `ANTHROPIC_API_KEY` from its environment so the CLI never silently switches to API billing.

## Run types

| Type | Pipeline | Use it for |
|---|---|---|
| Chapter | research → outline → prose + critique loop → ledger → commit | Writing a POV chapter |
| Research | research → ledger → commit | Lore questions, backstories, "how should the Sherden behave?" |
| Arc plan | research → arc plan → ledger → commit | Turning a big planned event into milestone sub-events |
| Lore | research → lore document → ledger → commit | Backstories, character and faction profiles, lore proposals you may adopt into prehistory |
| Design | research → visual spec → sketches → locked concept → ledger → commit | What a people, figure, mark, creature or item looks like, as text ([Visual canon](#visual-canon)) |
| Style | style guide → sample images → ledger → commit | How images are rendered, proven by sample images you pick ([Images and styles](#images-and-styles)) |

Researchers run in parallel and are ticked per run. Ticking none skips research and its gate.

- **Antiquarian**: Bronze Age grounding. Weapons, dress, customs, bureaucracy, logistics.
- **Historian**: analogues from any era, such as the Praetorian Guard for the Sherden.
- **Mythographer**: analogues from fiction and myth, such as the Kingsguard. Always labeled as fiction.
- **Psychologist**: character wants, fears, competing obligations and friction.

Researchers can use web search and can read anything you drop in `lore/sources/` (notes, PDFs, articles).

Each researcher returns three things:

- **Background**: context to understand the material. It settles nothing about the story.
- **Proposals**: story and lore ideas, each one short idea of one kind (characterization, plot or world), one step finer than the brief, plus 2-3 rival options for how it plays out: you pick one or none. What the idea draws on (an analogue, a source story) sits in a collapsed **Based on** line and never reaches later steps.
- **Sources**: a numbered list. The text cites them only as superscript numbers, and they live on the **Sources** tab, numbered across the whole run.

## Gates

The graph pauses before each gate. The paused output appears in the center column, where you can edit it.

1. **Research review**: each researcher proposes at most 3 ideas, each one idea of one kind (plot, characterization or world). When there are more than 3 in all, the **research editor** keeps the strongest distinct ones (at most `MAX_PROPOSALS`, default 8), folds near-duplicates together and lists the rest under **Cut by the editor**, where you can bring one back. The Research tab switches between **Background** and **Proposals**. **Review proposals** opens a popup that steps through them (← →). On each one you can note any part, answer its questions, add an overall note, and **Accept**, **Maybe** or **Reject** (keys A / M / R; **Maybe the rest** and **Reject the rest** decide everything left). Accepted ones reach later agents as settled; accepted with a note means accepted with those changes. Maybes reach them as open ideas that are never recorded as canon. Rejected ones are removed. Every proposal needs a decision before you can resume. Decisions are saved to `runs/<id>/proposals.json`. Below the research, write **your notes on the research** (answers, decisions, corrections). Your notes are editable at every later gate too, are saved to `runs/<id>/notes.md`, and are placed above every later agent's task as the highest-priority input.
2. **Outline review**: edit the beat sheet, the arc plan, or the lore document. The Arcmaster returns the arc plan as structured milestones (title, what happens, characters, what it follows from) plus an overview and risks; edit, reorder, add or remove milestones here. Each milestone then becomes a sub-event row on the ledger as is, in that order, landing on its characters' timelines.
3. **Final prose review**: edit the chapter. The critic's notes are shown above it.
4. **Image review** (style runs, later design runs): pick images, edit, mix or vary them, then **Approve picks**. See [Images and styles](#images-and-styles).
5. **Lore ledger review**: accept, edit, reject or add proposed lore changes, answers, questions and sub-events. Every row starts ticked; untick what you don't want. In lore runs the loremaster's body only states what is established (your brief, canon, accepted proposals, your notes and answers; where your brief changes canon, it writes your version and lists what it supersedes under **Canon conflicts**); gaps become its **Proposed open questions** and loose ideas its **Hooks** (at most 8 of each). Each of those arrives here as its own row. When the brief or your notes ordered changes to existing lore, they come first, under **Changes to canon**. Kept questions join **Open questions** in the Canon column (answer one on its card and it is committed already answered, so later agents treat it as settled); kept hooks join the **Hooks** tab, where you can also add and delete your own. Hooks are notes for you: agents never see them.

At any gate you can **Regenerate** that step with notes ("make beat 3 a betrayal"). At the research gate the notes are corrections that should hold for the rest of the run, so each one is appended to **your notes on the research** (edit or remove them there) and every later agent sees all of them, the research editor included. At the prose gate this is **Force rewrite**: the writer revises the current draft against your notes. Resuming always reloads the canon, so lore edits you made while paused are picked up.

The critic loop is automatic. A failed draft goes back to the writer with the critique, up to 3 times (`MAX_REVISIONS`), then escalates to you.

## Lore model

```
lore/prehistory/*.md     your seed canon. Free-form markdown, any number of files. Runs write here only
                         through prehistory edits you keep at a lore run's ledger gate.
lore/open_questions.json things not yet settled. You add them; runs may answer them or raise new ones.
lore/events.json         where you want the story to go. Arcs (multi-chapter) and chapter events, with sub-events.
                         Each is a world event (Elam attacks Babylon) or a personal one (someone dies saving Aegon).
lore/timelines.json      the order each character lives through their events (edited in the Arc planner)
lore/sources/            reference material for the researchers
lore/entities.json       base entities of the visual canon and your overrides (design runs add the rest)
runs/<id>/ledger.json    what each committed run changed
runs/<id>/prehistory_undo.json  the prehistory files before and after a lore run's edits, for Revert
runs/<id>/lore.md        a lore run's approved document
runs/<id>/spec.json      a design run's approved visual spec
runs/<id>/style.json     a style run's approved style guide
runs/<id>/candidates/    every image the run generated, each with a .json record (gitignored)
runs/<id>/assets/        the images kept at commit, with their records (images stored with Git LFS)
runs/<id>/notes.md       your notes on the research for that run
runs/<id>/proposals.json research proposals with your decisions, notes and answers
runs/<id>/sources.md     the run's numbered research sources
```

## Arc planner

**Arc planner** in the top bar opens a shared bank of events (world and personal) and one timeline per character: `Start → + → event → + → event → + → End`. Drag an event from the bank onto a `+`, or click a `+` to pick one or create a new one there. Being on a character's timeline means that character takes part. The **World** timeline orders world events.

There is no single global sequence to maintain. The **Story order** view derives it from all timelines together: an event comes after everything that precedes it on any character's timeline, and events with no constraint between them share a row. If two timelines contradict each other the view says which events could not be ordered. Events a character takes part in but that you haven't placed yet are listed under the timeline and don't affect the order. Agents see both the story order and every timeline.

A lore run's document is a proposal. From the ledger gate or after commit, **Adopt into prehistory** in the Lore doc tab appends it to a prehistory file you pick (or a new one). Runs never write prehistory on their own: only prehistory edits you keep at a lore run's ledger gate (below) and instructions you type in the [command bar](#command-bar) do.

### Changing existing lore

A lore run stays inside canon unless its brief or your notes order a change. Then:

- **Research gate**: a proposal that carries the change through lists the entries it would change, each as was → becomes, and is tagged **changes canon**. Proposals that change canon without your order are cut by the research editor.
- **Outline gate**: the lore document's **Canon conflicts** section lists every entry the change touches.
- **Ledger gate**: **Changes to canon** holds one card per change, shown as a word diff:
  - **revises a fact**: a new version of a Present fact. Commit puts it in the old fact's place under its own id, so an earlier edit you made to the old fact no longer applies.
  - **removes**: a Present fact or an open question that is no longer true.
  - **prehistory edit**: a passage of a prehistory file rewritten or removed. Click ✎ to fix the quoted passage or its replacement. A passage that can't be found exactly once arrives dropped with the reason, and Commit refuses while a kept edit doesn't fit.
- **Revert** brings the old facts and questions back and puts prehistory passages back: the whole file if nobody edited it since, otherwise passage by passage, with a warning for any it can't place. **Restore** applies them again.

Present lines in every agent's canon carry the fact's id (`[lore-tiye-3 · ai]`) so agents can name what they change.

**Present** lore is never stored as one file. It is rebuilt by replaying the ledgers of committed runs in commit order, like replaying git commits. Reverting a run marks it reverted, so its lore changes, answers, new questions, event progress and prose all drop out together. Restoring brings them back.

## Visual canon

A **design** run settles what something looks like, as text, before any image is made. It designs one **entity**: a culture kit (what a people share: palette, materials, motifs), an archetype (a whole figure, such as a Sherden mercenary), a mark (a visible trait such as Rylit eyes), a character, a creature or an item. Each entity has a permanent typed id (`kit-sherden`, `arch-sherden-mercenary`); renaming it later keeps the id, which is what images and later runs point at.

The run is research (the Antiquarian by default, steered to the visual record) → the **Designer** writes the **visual spec** (summary, silhouette, size, palette, materials, motifs, separable components, marks, what to avoid) → you edit it at the outline gate, along with the entity's name, aliases, parents and marks → ledger → commit. The ledger rows are built in code from the approved spec; at the ledger gate **Back to the spec** returns to the outline gate to change it. The spec describes the thing, never the picture: art style belongs to a style, so the same spec can later be rendered in the book's style and in a game's.

Entities inherit: an archetype built on a kit gets the kit's palette, materials and motifs unless it overrides them, and marks attached to any entity apply to everything built on it. Every agent's canon includes a one-line **Visual canon** entry per entity, so the Writer describes a Sherden the same way in every chapter. Browse the full specs under **Visual canon** in the canon browser. Reverting a design run removes its entity and spec like any other ledger rows; the revert warns about later runs that built on it. For an archetype, character, creature or item, the run then makes images (tick **Make images** when creating it): **concept sketches** (mid tier, `SKETCH_BATCH`, default 4) drawn from the spec, which you pick, edit, vary or mix at the image gate, then one **locked concept** (premium tier) made from the sketch you picked. The subject is shown alone on a plain background in neutral light, rendered realistically, so the design can be judged without a style. **Change the spec** at an image gate returns to the spec; approving it again makes a new batch. The picked concept is committed with the spec and shown with the entity under **Visual canon**; it is marked stale when the spec (or a parent's) changes later. Kits and marks stay text only. The spec is not yet rewritten to match the picked image, and a design can't yet be rendered in a style.

## Images and styles

Images are made by Google's Gemini image models through `backend/imagegen.py`, in two tiers: **mid** (`gemini-nano-banana-2.1`, about $0.05 an image at 1K) for exploring and **premium** (`gemini-3-pro-image`, about $0.14 at 1K) for finished images. Image calls are a real bill, unlike Claude usage, so they are counted and capped on their own.

A **style** run settles how images are rendered, apart from what they show, so the same Sherden spec can be drawn in the book's style and later in a game's. The **Designer** writes a **style guide** in two parts:

- **Treatment**: how surfaces and forms are rendered in every image (medium, realism, brushwork, edges, how bronze and linen read). Turnaround sheets for 3D will use only this, under flat light.
- **Direction**: lighting, composition, palette and mood of finished scenes (samples and illustrations).

Plus a summary and an **avoid** list of rendering traps (painted frames, plaques, signatures). Edit the guide at the outline gate and press **Approve and generate**. The **Art director** then writes the image prompt: it states the rendering outright and never says "a painting of" (models draw that literally, frame and all). Code appends a fixed format clause and the avoid list, and two premium samples are made.

At the **image review** gate (the **Images** tab):

- **Pick** the images to keep (the checkbox, or open one with a click; ← → move between them).
- **Edit** an image: "change only this", everything else stays.
- **Variations** of one image, or **More from the prompt** with an optional nudge, in either tier.
- **Mix** two or more picked images with an instruction.
- **Discard** or restore. Blocked or failed calls are kept with the reason.
- **Write a new prompt** (Regenerate) to have the art director start over from your notes. Earlier images stay pickable.

Every action shows its estimated cost and comes back to the same gate with the new images marked *new*. **Approve picks** builds the ledger: the style entity, its guide and one row per picked sample. **Back to the images** at the ledger gate returns to pick again. Commit copies the kept images from `candidates/` to `assets/`; reverting the run takes the style out of canon (the files stay, so restoring brings it back). Committed styles and their samples are listed under **Visual canon → Styles** in the canon browser. Styles never enter the agents' canon: they are about pictures, not the story.

**Spend caps** (enforced before every call and on every action, with an estimate reserved per call): `MAX_IMAGES_PER_RUN` (40), `MAX_IMAGE_SPEND_PER_RUN_USD` (5), `MAX_IMAGE_SPEND_PER_DAY_USD` (20, across all runs, midnight UTC). When a cap stops a batch the run still pauses at the gate, with a notice saying which cap. The images tab shows the run's spend against its cap and today's spend.

A Retry or Cancel never pays twice: each image is written to disk as it returns, and a retried batch skips the ones already there. Each image's record (`<id>.json` beside it) keeps the full prompt, model, tier, size, references, parents, usage and cost; open an image to see it.

Your manual edits to questions and events are stored as overrides and always win over what runs proposed. Manual present-lore notes can be attached to a run (reverted with it) or kept general.

## Command bar

The bar under the title takes a plain instruction ("rename Pentawer to Pentaweret everywhere", "Tiye is 15 at the wedding, not 14") and hands it to the **Commander**, an agent that edits the files for you in the background. Enter runs it, Shift+Enter adds a line, and the dropdown picks its model (default `MODEL_COMMANDER`, else Opus).

- **What it can touch**: `.md` and `.json` files under `lore/` and inside run folders, nothing else. It can't touch `lore/sources/`, `metrics.json` or app code, can't create files under `runs/`, and can't change a run's id, type, status, order or dates. Every write is checked by path before it happens (`commands.write_denied`); refused writes are listed on the command.
- **Runs in progress**: a run paused at a gate, or finished, keeps its working text in its checkpoint (that's what the Sandbox shows, and gates write it back to disk on resume). Before the command, those fields are exported to `runs/<id>/_draft/` so the agent can edit them too, and afterwards the changed ones are written back into the checkpoint without moving the run (`backend/command_drafts.py`). A run that stopped on an error is skipped, with a warning.
- **All or nothing**: everything editable is snapshotted first. If the agent fails, you cancel, the server restarts mid-command, or the edits leave a file the app can't load (broken JSON, a changed protected field), every edit is rolled back.
- **While it runs**, other writes (starting or resuming runs, lore edits) are refused with a 409, since they would collide with it. A command can't start while a run is working.
- **When it finishes** the panels reload, and the bar shows what changed. **View changes** opens each file's diff with the changed words highlighted; **Undo** restores everything the command changed, unless you have edited one of those files or fields since. **History** lists recent commands. Records are in `data/commands/`.

With `FAKE_LLM=1` the Commander only simulates `rename A to B` (a whole-word replace), which is enough to try the flow.

## Metrics

**Metrics** in the top bar shows what runs cost and how your reviews went, totalled across all runs, with a row per run that expands to its detail:

- **Usage**: cost, agent calls, turns, input tokens (uncached, cache read, cache write), output tokens and web searches, by node or by model. Cost is the API-equivalent figure the CLI reports; on a subscription it measures usage, not a bill.
- **Time**: *active* is time agents spent working; *waiting on review* is time a run sat paused at a gate.
- **Research review**: accepted / maybe / rejected counts and the accept rate, overall, per researcher and per proposal kind, plus proposals the editor cut.
- **Loremaster review**: how often the lore doc (or outline / arc plan) was regenerated and whether you approved it as written or edited it; ledger rows kept vs dropped, per kind, with rows you added and questions you answered.
- **Prose review**: the Grand Critic's verdict and score for each draft, automatic revisions, your force rewrites, and whether you edited the approved prose.
- **Images (billed)**: image spend, calls, picks and blocked calls, plus today's spend. Each call is an `image_call` event; actions you take at the image gate are `image_action` events.

Each review panel has a model filter (*All models* by default, then every model that has made a call). A filtered panel only counts work that model produced: proposals from researchers that ran on it, a lore doc / outline / arc plan whose author ran on it, a ledger the Archivist wrote on it, and prose the **Writer** wrote on it (the critic's own model does not matter). Reviews are attributed through the run's `llm_call` events, so older runs filter too.

Each run logs events to `runs/<id>/metrics.json` (`backend/metrics.py`); the view is computed from those files. Runs from before metrics existed are backfilled once from the checkpoint, `proposals.json` and the final ledger, and are tagged *partial*: their cost and decisions are there, but tokens, active time, regenerations and edits were never recorded. A dash means no data, not zero.

## Layout

```
backend/
  graph.py         the StateGraph (read its docstring for the LangGraph concepts used)
  nodes/maestro.py deterministic router: decides the next node from state
  nodes/*.py       one file per node: researchers, weaver, arcmaster, loremaster, writer, grand_critic, archivist,
                   designer, art_director, image_gen (code), registrar (code), gates, commit
  prompts/*.md     every system prompt. Edit these to tune voice and tone.
  prompts/versions.json  versioned prompts: name -> version in use. Each has a folder with one file
                   per version (prompts/historian/v1.md, v2.md). Change the version here to switch;
                   it applies from the next agent call.
  runner.py        Claude Agent SDK wrapper (one function: run_agent; write_guard unlocks Edit/Write by path)
  imagegen.py      image providers (Gemini, fake), prices, cost from usage, spend caps
  assets.py        image files and their records: candidates, commit to assets/, previews
  visual.py        entities, visual specs, style guides and their ledger rows
  commands.py      the command bar: snapshot, write guard, validation, rollback, diffs, undo
  command_drafts.py  exports paused/finished runs' state for a command and writes the edits back
  metrics.py       per-run event log (runs/<id>/metrics.json) and the Metrics summaries
  lore.py runs.py  files on disk, ledger replay, revert
  app.py           FastAPI endpoints, background graph runs
frontend/          Vite + React + TypeScript control deck
tests/             graph routing, lore ledger, metrics, HTTP end-to-end (fake LLM)
```

## Configuration

Per-node model and effort live in `backend/config.py`. The writer uses `claude-fable-5-1`; everything else uses `claude-opus-5-5`. Override any of them without code changes:

```bash
MODEL_WRITER=claude-opus-5-5 EFFORT_HISTORIAN=medium MAX_REVISIONS=2 .venv/bin/uvicorn backend.app:app
```

Those are only defaults. Each run can pick its own models in the control deck: the new-run form has a dropdown beside every researcher and the research editor, and whenever the run is paused, a **Next:** row above Start / Resume picks the model for the agent(s) that run next (Writer and Grand Critic together at the outline gate of a chapter). The choices are saved on the run (`meta.json` and the checkpoint's `models`), so Retry and Regenerate reuse them. The dropdown options are `config.MODELS`.

**Images.** Put `GEMINI_API_KEY` in `.env` (gitignored), or better, point `GEMINI_API_KEY_FILE` at a file outside the repo, since researchers can read files in the tree. The key is taken out of the environment at startup, so no Claude agent process ever sees it. `FAKE_IMAGES=1` makes placeholder images (priced as the real tier would be, nothing billed) while Claude stays real, for tuning the designer and art-director prompts; `FAKE_LLM=1` fakes both. Other settings: `IMAGE_MODEL_MID`, `IMAGE_MODEL_PREMIUM`, the caps above, `IMAGE_CONCURRENCY` (4 calls at a time) and `IMAGE_TIMEOUT_S` (240). Prices live in `config.IMAGE_PRICES`; check them against Google's pricing page when a model changes.

Committed images are stored with Git LFS (`.gitattributes`). Run `git lfs install` once per clone before committing them; without LFS a clone has the image records but not the files, and the app shows those images as missing.

Checkpoints are in `data/checkpoints.sqlite`, one thread per run, so a paused run survives a server restart. The usage panel shows the API-equivalent cost the CLI reports for each node; on a subscription that is a measure of usage, not a bill. See [Metrics](#metrics) for totals across runs.
