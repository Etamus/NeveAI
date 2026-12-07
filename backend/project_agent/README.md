# Preview repair worker

One NDJSON conversation patches one in-memory code file (UTF-8, up to 4 MiB).
An explicit card edit uses `mode:"edit",instruction`; a preview repair uses a
diagnostic, which is never treated as a user instruction. Inference goes
through the parent only. Neither path provides a shell or edits host files.

| Direction | Message |
| --- | --- |
| In | {type:"start",filename,source,diagnostic,stack_symbols?,model,lang,language,contextWindow,maxTokens} |
| Out | {type:"step",text} or {type:"inference",id,body} |
| In | {type:"completion",id,body}, a matching completion with error, or {type:"cancel"} |
| Out, once | {type:"result",ok:true,source} or {type:"result",ok:false,reason} |

The form keeps the original target in artifact_edit.name/source/language.
The Python bridge takes the raw preview message from the last user turn (or an
explicit artifact_edit.diagnostic). It forwards up to the first four entries of
artifact_edit.stack_symbols that are distinct ASCII identifiers, at most 80
characters, occurring as whole names in the original. They remain separate from
the visible chat message. Older worker start packets using prompt, including
the legacy {artifact,error} envelope, are still readable.

The patch prompt labels the diagnostic as data. For large documents a static
parser coordinate, a matching stack function, or a diagnostic literal selects
a bounded excerpt. Generated bundle coordinates are not document offsets.
Larger requests may navigate a bounded source index to select sections instead
of resending the full code. No arbitrary prefix is edited. Every replacement must match exactly once in the original and
lie inside the supplied range. Batches are atomic; retries receive the original,
not a partially repaired candidate.

The validator parses recognized inline HTML scripts and styles as well as
standalone JavaScript/JSX, JSON and CSS. For a reported undefined identifier it
checks whether the original contains an unresolved reference and rejects a
candidate that leaves it unresolved or introduces a different unresolved name.
When an HTML entry is available the production worker also runs the original
and proposed revisions in a local browser. A bounded declarative interaction
plan is held constant across revisions and retries. Browser errors or failing
checks prevent publication. Opening a page or capturing an image is not proof
of all its behavior. Context-dependent patches without a behavioral witness
also require a separate verdict grounded in exact before/after citations.
Standalone code without a runnable page gets static checks, not a fabricated
execution result. Unsupported extensions are rejected.

Only success can be published, under a new file ID. A refusal, incomplete patch,
cancellation or exhausted budget returns no source. At most three attempts share
the existing task deadline and inference budget.

Run npm test here for the CPU-only worker tests with scripted completions.
