# Local coding agent

The Python bridge admits two tasks: automatic review of a completed HTML answer
(`mode:"review"`) and incremental edits to the latest eligible code in the active
chat branch (`mode:"edit"`). Pi Agent Core calls the model already running in
llama.cpp through the parent. The worker cannot execute a shell or edit host files.

During an edit the worker can search across the files of the current artifact,
inspect declarations and imports, and apply atomic exact substitutions across
existing code files in that revision. The original and any unrelated files remain
untouched. Automatic review of a Markdown answer still replaces only its selected
code block. The worker cannot create host files or install a missing runtime.

The sandboxed browser can explore visible controls and replay bounded inputs when
an offline HTML entry is available. Exploration never approves a revision or
changes a frozen test. Its trace reports which controls changed and which errors
appeared after each action. Opening a page and obtaining a screenshot do not establish
that every feature works. Standalone source gets static checks. Old tool messages
can be replaced by a checkpoint of the latest diagnostics and frozen checks when
the prompt does not fit. The task budget counts cache misses and generated tokens
where the runtime reports reliable usage; the context meter still shows the full
prompt occupying the window. Time, inference and revision limits remain in place.

If the first interactive replay is inconclusive, the worker can use the proposed
patch to plan a more targeted replay. It must reproduce the reported failure in
the original before it can count the same replay passing in the revision as
behavioral verification. If the failure cannot be reproduced, the worker reports
the limited coverage instead.

The saved artifact can carry up to three reproduced before/after checks. An edit
of that saved revision replays them without asking the model to create new tests.
If a passing test regresses, the candidate is rejected, not published by a fallback.
The optional dependency lookup follows local imports only within the artifact and
returns small excerpts for the requested symbol; single-file edits use normal search.

For Three.js visibility issues the replay can measure whether an object contributes
pixels through the application's camera, using two small offscreen renders inside
the test frame. A scene-graph visibility flag, a successful load or a screenshot
alone is not evidence that the object is visible. Unsupported renderers are
reported as unavailable, not as an invisible object.

| Direction | Message |
| --- | --- |
| In | `{type:"start",mode,instruction,filename,source,model,...}` |
| Out | `{type:"step",text,screenshot?}` or `{type:"inference",id,body}` |
| In | `{type:"completion",id,body}`, a matching completion error, or `{type:"cancel"}` |
| Out, once | `{type:"result",ok:true,source,files?}` (changed siblings only) or `{type:"result",ok:false,reason}` |

When the browser captures evidence, the worker reports at most one failing and
one passing frame, deduplicated by image hash. Images are not in tool results or
model prompts. Saved chats use an authenticated file reference for each capture.

Only accepted edits are published as a new file. A failed optional review keeps
the original response intact. See [runtime setup](../../docs/project-agent-runtime.md)
and run `npm test` in this directory for scripted worker and browser checks.
