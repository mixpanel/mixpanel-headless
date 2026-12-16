# Extraction Ledger — count reconciliation (D10)

`conformance/vectors/manifest.json` is authoritative; every table below is
a prose snapshot of the committed extraction run.


## 2026-12-15 re-pin: stamp `3ac8544` → `276e530` (release 0.6.0: business context on the Platform API, credentials kept out of errors)

The once-per-release re-pin for 0.6.0 (README, "When to re-pin"). The
stamp is the release commit, `276e5302c5c9287d0440b5778c552973c53a6bd9`
(PR #301). These PRs reached `main` after the `3ac8544` re-pin (#293):

- PR #295 `feat: move business context to the v1 Platform API` →
  `76c458dc`
- PR #297 `ci: remove the unused Claude and Codex workflows` →
  `31575414` (tooling only)
- PR #298 `feat(plugin): treat Mixpanel data as untrusted and pre-approve
  only fixed read-only commands` → `1e9c4a87` (plugin text plus its
  tests)
- PR #299 `fix: keep credentials out of error messages` → `1bb55dee`
- PR #300 `fix(replays): bound the recording text and the DOM walk of
  the analyzer` → `e53fa4dc`
- PR #294 `ci: patched PyPI publish action, checkouts without the job
  token, actions.lock` → `1b172166` (tooling only)
- PR #301 `Release 0.6.0` → `276e5302`

Two conformance PRs merged before this one, and both change
`conformance/` only: PR #302 `fix(conformance): record past an injected
token resolver and a patched client class` → `eee604e0`, and PR #303
`fix(conformance): exclude a client subclass and the custom header env`
→ `4663689f`.

### Why `276e530` is the honest stamp

`git diff --quiet 276e530 origin/main -- src tests pyproject.toml
uv.lock` passes: after the release, only the two conformance PRs reached
`main`. So `276e530` names the exact library code and locked
dependencies that this corpus was recorded from. Interpreter and
`tool_versions` are unchanged from the committed manifest.

### Recorder fixes the extraction needed (PRs #302 and #303)

The new tests of #299 broke the record run in two ways and left five
vectors that the runner could not replay. The Conformance workflow on
`main` failed from #299 until #302 merged.

1. **An injected token resolver (#302).**
   `test_padded_token_is_stripped[static]` gives an `oauth_token`
   account an inline token and injects a resolver that returns a
   different one. The session-relative authorization check took the
   header for a leaked credential and stopped the whole run. A Bearer
   mismatch on a client whose resolver is not exactly
   `OnDiskTokenResolver` now excludes the capture as
   `unserializable_input`. Any other mismatch still stops the run.
2. **A patched client class (#302).** Two tests replace
   `api_client.MixpanelAPIClient` with a factory. The recorder imported
   the class at each call, got the factory, and `isinstance` raised
   `TypeError` inside the wrapped call. The recorder now reads the
   client classes once, at activation.
3. **A test subclass of the client (#303).** `_UncheckedBearerClient`
   overrides `_get_auth_header` and sends a bearer that the library
   would strip. The runner rebuilds a plain client, so 3 vectors failed.
   A call through a strict subclass of `MixpanelAPIClient` is now
   `unserializable_input`. A `MagicMock(spec=MixpanelAPIClient)` passes
   `isinstance` and is not a subclass. The first version of the rule
   missed that and wrongly excluded 393 captures; a measured record run
   caught it before review.
4. **The custom header from the environment (#303).** Tests that set
   `MP_CUSTOM_HEADER_NAME` and `MP_CUSTOM_HEADER_VALUE` expect that
   value masked in error text, and a vector cannot carry the
   environment, so 2 vectors failed. These captures join the new
   `env_custom_header` bucket, which works like `env_base_url_override`.

### Invocation

```bash
just conformance-record \
  --mp-record-date=2026-12-15 \
  --mp-record-commit=276e5302c5c9287d0440b5778c552973c53a6bd9
uv run python -m conformance.contract.generate_contract \
  --generated-from 276e5302c5c9287d0440b5778c552973c53a6bd9
```

All four authored generators (`gen_help_vectors`, `gen_b0_vectors`,
`gen_replay_analyze_vectors`, `gen_replay_mobile_vectors`), run with
each bundle's own stamp, produce the committed bundles byte for byte, so
every authored bundle keeps its stamp. The analyzer bounds of #300 do
not change the output for these well-formed recordings.

Record run: **12,128 passed, 1 skipped, 579 deselected, 0 failed**
(11,725 → 12,128). The recorder wrote 3,869 vectors, and no stale bundle
file was left behind.

### Headline counts (manifest `counts`)

| Field | `3ac8544` | `276e530` | Δ |
|---|---:|---:|---:|
| `total` (extracted) | 3,848 | 3,869 | +21 |
| `by_kind.builder` / `wire` / `validation-error` | 2,150 / 1,607 / 91 | 2,150 / 1,628 / 91 | 0 / +21 / 0 |
| `with_setup` | 142 | 142 | 0 |
| authored bundle files | 17 | 17 | 0 |
| authored vectors | 417 | 417 | 0 |

Every added vector is `wire`. By capability: `entities` +18,
`data-governance` +2, `auth` +1. `discovery` gains one vector and loses
one. The other capabilities do not change.

Exclusions: `cli` 721 → 729 (+8), `env_base_url_override` 34 → 39 (+5),
`env_custom_header` 0 → 11 (new), `hypothesis` 647 → 652 (+5),
`no_seam_hit` 4,984 → 5,189 (+205), `unserializable_input` 35 → 39 (+4),
`wire_call_no_transport` 864 → 929 (+65). The other buckets do not
change. Most of the growth is the new tests of #295 and #299.

### What changed

- **`entities/test_workspace_business_context.jsonl`** +28 −12 lines
  (net +16 vectors): the move of #295 to the v1 Platform API. By id, 19
  vectors are new, 3 are gone, and 9 change in place. The new ones are
  mostly `workspace.get_business_context` (11): the Platform API hosts,
  the RFC 9457 error mapping, and `updated_at`. `clear_business_context`
  now sends a `DELETE` in place of an empty `PUT`.
- **Four new extracted bundles**, 7 vectors in all, from the
  credential-redaction tests of #299:
  `auth/test_credential_redaction.jsonl` (1),
  `data-governance/test_credential_redaction.jsonl` (2, the lookup-table
  transport errors), `discovery/test_credential_redaction.jsonl` (1),
  and `entities/test_credential_redaction.jsonl` (3).
- **Two vectors withdrawn** by the new `env_custom_header` bucket:
  `discovery/test_api_client.jsonl` loses
  `test_mp_custom_header_can_override_user_agent`, and
  `entities/test_settings_headers.jsonl` loses
  `test_session_headers_take_precedence_over_env_on_collision`. Both
  replayed only because the runner does not check a header that comes
  from the environment, so they did not check what their tests are
  about.
- **`api-index.json`** does not change.
- **Contract:** three of the six files change in content.
  `error-codes.json`, `literal-aliases.json`, and
  `coverage_overrides.json` do not (stamp only, or no change).
  - `help-registry.json`: 709 signatures as before. Two changes that
    **the TypeScript port must follow**: the `BusinessContext`
    signature gains the keyword-only `updated_at` (#295), and the
    `Account` alias doc now names
    `pydantic.TypeAdapter(Account, config=ConfigDict(hide_input_in_errors=True))`
    (#299).
  - `tag-universe.json`: `datetime` occurrences 278 → 280, from the
    `updated_at` vectors. Corpus-derived, not new API.
  - `model-coverage.json`: the `BusinessContext` golden vector for
    `clear_business_context` moves from the removed
    `test_clear_sends_empty_content_put` to its `DELETE` successor.

  Measured structurally, by parsing each file and dropping the
  `generated_from` keys (see the 0.5.0 entry for why a line diff fails).
- **Every other extracted bundle** changes only its `source_commit` /
  `extraction_date` stamp (194 bundle headers plus the manifest).

### Verification

- `uv run pytest conformance/tests -o addopts="" -q` → 670 passed.
- `uv run pytest conformance/runner -o addopts="" -q` → 4,286 passed
  (3,869 extracted + 417 authored).
- `just conformance-stamps` → `stamp check: CLEAN (all stamps reachable
  from main; stamp moved with content)`.
- CI drift command (re-extract to `/tmp/re-extract` with the committed
  stamps and `HYPOTHESIS_PROFILE=ci`, then `conformance.record.diff`) →
  record run `12,128 passed, 1 skipped, 579 deselected`; `drift check:
  CLEAN (byte-identical within D8 scope)`.
- `uv run mypy conformance/` passes.
- `just conformance-smoke`, run after the re-pin commit → **PASS**:
  control clean (0 failing), and all 14 sabotage patches apply and are
  caught. No patch needed a move this time. The run refreshes the
  committed `conformance/smoke/last-run.json`.

After this PR merges, the TypeScript port sets
`conformance-runner/corpus.config.json` `sourceCommit` to
`276e5302c5c9287d0440b5778c552973c53a6bd9` and runs `npm run
sync:corpus`.


## 2026-11-18 re-pin: stamp `496fc50` → `3ac8544` (release 0.5.0: the credential bridge removed)

The once-per-release re-pin for 0.5.0 (README, "When to re-pin"). The
stamp is the release commit, `3ac854497758d84c76f0cc63e3735a0c177f2787`
(PR #290). These PRs reached `main` after the `496fc50` re-pin (#274):

- PR #275 `Plugin: saved metrics first, custom events, and the 0.4.0
  floor` → `6625afa` (plugin text plus its tests)
- PR #276 `chore(review): refresh Copilot config and share one review
  brief` → `3334a06` (tooling only)
- PR #277 `chore(review): one home for per-folder review notes, with a
  sync test` → `c27d7d8` (reviewer config plus its test)
- PR #278 `chore(review): add a code-review skill for Copilot code
  review` → `fbed0c5` (reviewer config plus its test)
- PR #284 `chore: remove spec kit and archive the design specs` →
  `ed43a4ae` (comment removals in `src/`, no behavior change)
- PR #285 `refactor(auth)!: remove the credential bridge` → `4a4df6b2`
- PR #288 `Add Amp orb setup script` → `83a0cf82` (tooling only)
- PR #286 `fix(api-client): raise at once on a 429 with a long
  Retry-After` → `025fac49`
- PR #289 `ci(docs): skip Pages deploy on forks` → `6fca9a46` (tooling
  only)
- PR #287 `fix: honor ID and name filters, explain permission errors,
  scope query_origin` → `4709dd06`
- PR #290 `Release 0.5.0` → `3ac85449`

Two conformance PRs merged before this one, and both change
`conformance/` only: PR #291 `fix(conformance): keep warning provenance
under a wrapped seam` → `6ca99e45`, and PR #292 `fix(conformance):
exclude two kinds of capture a replay cannot reproduce` → `97ccde71`.

### Why `3ac8544` is the honest stamp

`git diff --quiet 3ac8544 origin/main -- src tests pyproject.toml
uv.lock` passes: after the release, only the two conformance PRs reached
`main`. So `3ac8544` names the exact library code and locked
dependencies that this corpus was recorded from. Interpreter and
`tool_versions` are unchanged from the committed manifest.

### Recorder fixes the extraction needed (PRs #291 and #292)

The first extraction at `3ac8544` had three problems across two PRs.

1. **Warning provenance (#291).** `Workspace.properties` warns about
   classified properties with a fixed `stacklevel`, counted for the
   unwrapped chain. The seam wrapper adds a frame, so the warning named
   `conformance/record/plugin.py` and
   `test_classified_warning_points_at_the_caller_of_workspace_properties`
   failed, landing in `freeze_incompatible` — a bucket every earlier
   extraction kept empty. The recorder now replaces `warnings.warn` for
   the life of a session and skips seam-wrapper frames when counting.
   One limit is recorded in the shim's docstring: a caller that passes
   `skip_file_prefixes` and whose prefixes match a frame gets a warning
   one frame too far up. No code here and no installed dependency passes
   that argument.
2. **A test-owned clock (#292).** `test_reads_share_one_time_budget` and
   `test_read_gets_half_of_the_time_budget_for_each_phase` install their
   own `time.monotonic` and move it from inside their transport handler.
   At replay the handler never runs, the read budget never shrinks, and
   the library sends one more request than was recorded. These captures
   now join `test_local_clock`, which until now covered only a mocked
   `date` attribute on a module, and only module-level builder entries.
3. **A mock over a seam (#292).**
   `test_unexpected_read_failure_raises_the_original_403` and
   `test_non_library_error_in_follow_up_is_not_relabeled` stand a mock in
   for a library method, which suppresses traffic the real method would
   send. These captures join the new `patched_library_seam` bucket. The
   session compares each of the 543 wrapped targets against the
   replacement it installed; one sweep costs about 170 microseconds,
   about two seconds over a full run.

### Invocation

```bash
just conformance-record \
  --mp-record-date=2026-11-18 \
  --mp-record-commit=3ac854497758d84c76f0cc63e3735a0c177f2787
uv run python -m conformance.contract.generate_contract \
  --generated-from 3ac854497758d84c76f0cc63e3735a0c177f2787
```

All four authored generators (`gen_help_vectors`, `gen_b0_vectors`,
`gen_replay_analyze_vectors`, `gen_replay_mobile_vectors`) produce the
committed bundles byte for byte apart from the stamp, so every authored
bundle keeps its stamp. This differs from the 0.4.0 re-pin, where the
help bundle gained two domains.

Record run: **11,725 passed, 1 skipped, 579 deselected, 0 failed**
(11,581 → 11,725). The recorder wrote 3,848 vectors, and no stale bundle
file was left behind.

### Headline counts (manifest `counts`)

| Field | `496fc50` | `3ac8544` | Δ |
|---|---:|---:|---:|
| `total` (extracted) | 3,709 | 3,848 | +139 |
| `by_kind.builder` / `wire` / `validation-error` | 2,150 / 1,468 / 91 | 2,150 / 1,607 / 91 | 0 / +139 / 0 |
| `with_setup` | 139 | 142 | +3 |
| authored bundle files | 17 | 17 | 0 |
| authored vectors | 417 | 417 | 0 |

Every added vector is `wire`. That fits the release: 0.5.0 removes the
credential bridge and fixes HTTP behavior, and adds no builder surface.

By capability: `metrics` +45, `entities` +32, `discovery` +23,
`bookmarks` +10, `streaming` +8, `behaviors` +6, `segmentation` +6,
`auth` +3, `cohorts` +3, `data-governance` +1, `engage` +1,
`pagination` +1. The other capabilities do not change.

Exclusions: `cli` 713 → 721 (+8), `env_base_url_override` 31 → 34 (+3),
`hypothesis` 644 → 647 (+3), `test_local_clock` 1 → 3 (+2),
`patched_library_seam` 0 → 2 (new), `raw_transport_no_entrypoint`
48 → 49 (+1), `wire_call_no_transport` 863 → 864 (+1), `no_seam_hit`
4,998 → 4,984 (−14), `uncoded_raise` 51 → 50 (−1). The last one is a
capture that the new detectors now take earlier. The other buckets do
not change.

### What changed

- **One new extracted bundle.** `auth/test_api_client.jsonl` (3 vectors)
  holds the `query_origin` scoping vectors of #287: `api_client.request`
  calls to an App API path, which now get exactly the parameters the
  caller passes.
- **Existing bundles with new or changed vectors (27 in all):**
  - `pagination/test_pagination.jsonl` +46 −45: the 429 handling of
    #286. A long `Retry-After` now raises at once, so the recorded
    interaction sequences are shorter.
  - `metrics/test_workspace_saved_metric_writes.jsonl` +38 and
    `metrics/test_api_client_saved_metrics.jsonl` +7: the edit-refusal
    reads of #287, which read each target to name it and its creator.
  - `entities/test_api_client.jsonl` +36 −18 and
    `entities/test_api_client_crud.jsonl` +9 −1: the repeated `id[]`
    filter of #287, which replaces the `ids=1,2` the server ignored.
  - `entities/test_lexicon_schemas.jsonl` +12 −12: the singular `name`
    filter of #287, one request per distinct name.
  - `discovery/test_discovery.jsonl` +12 −5 and
    `discovery/test_api_client.jsonl` +19 −3: the move from
    `/events/properties/top` to `/events/properties/toptypes`, so a
    project with classified properties no longer fails.
  - `streaming/test_api_client.jsonl` +9 −1,
    `bookmarks/test_api_client_bookmarks.jsonl` +9 −9,
    `bookmarks/test_api_client_crud.jsonl` +8 −1, and 17 smaller
    bundles: the rest of the 429 and filter work.
- **`api-index.json`** moves by one line.
- **Contract:** three of the six files change in content, and three
  change only their `generated_from` stamp. The release adds no coded
  guard, model, literal alias, or Workspace domain, so `error-codes.json`
  (164 codes), `literal-aliases.json` (41 aliases), and
  `coverage_overrides.json` are stamp-only.
  - `help-registry.json`: 711 → 709 signatures. The two that go are
    `accounts.export_bridge` and `accounts.remove_bridge`, removed by
    #285. **This is the contract change the TypeScript port must
    follow.** The domain, method, and hint counts do not move.
  - `tag-universe.json`: 107 tags as before, with three occurrence
    counts higher — `BulkUpdateMetricEntry` 6 → 50,
    `UpdateMetricParams` 23 → 49, `UpdateBehaviorParams` 5 → 10. These
    are corpus-derived counts, not new API: the edit-refusal vectors of
    #287 carry those three types far more often.
  - `model-coverage.json`: 135 models as before. The same three
    occurrence counts move, and two golden-vector references shift with
    the renumbered corpus — `Bookmark` 21 → 22, `Cohort` 20 → 21.

  Measure the contract structurally, by parsing each file and dropping
  the stamp keys. Every contract file is a single line of JSON, so a
  line-based diff that filters out lines holding `generated_from`
  discards the whole file and reports every one as stamp-only. That
  mistake reached the first revision of this entry and of PR #293, and
  both automated reviewers caught it.
- **Smoke patch S12** moves to the new location of the 429 retry
  boundary. #286 moved the `attempt >= self._max_retries` test out of the
  retry loop and into `_rate_limit_stop_reason`, so `git apply` refused
  the old patch. The sabotage is the same off-by-one, now on
  `if attempt >= retries` in that helper.
- **Every other extracted bundle** changes only its `source_commit` /
  `extraction_date` stamp (172 bundle headers plus the manifest).

### The frozen help fixtures still name the removed bridge API

`conformance/record/help_entries.json` freezes real `describe()` and
`search()` output so that an ordinary docstring edit does not churn the
help bundle; only a renderer change does. It has not been refreshed
since PR #249 created it, and the 0.4.0 re-pin did not refresh it
either. It therefore still lists `mp.accounts.export_bridge`, which #285
removed.

This is deliberate and not drift. The help vectors assert that the
renderer turns a given `HelpEntry` into given text, so the entry is test
input, not a claim about the current API. The live-derived part of the
corpus agrees with the shipped surface: no file under
`conformance/contract/` names a bridge symbol. Refreshing the fixtures
is its own deliberate act (`--refresh-entries`), and it would change
what the TypeScript port must match.

### Verification

- `uv run pytest conformance/tests -o addopts="" -q` → 653 passed.
- `uv run pytest conformance/runner -o addopts="" -q` → 4,265 passed
  (3,848 extracted + 417 authored). Before the re-pin the same command
  failed 105 vectors against 0.5.0 code.
- `just conformance-stamps` → `stamp check: CLEAN (all stamps reachable
  from main; stamp moved with content)`.
- CI drift command (re-extract to `/tmp/re-extract` with the committed
  stamps and `HYPOTHESIS_PROFILE=ci`, then `conformance.record.diff`) →
  record run `11,725 passed, 1 skipped, 579 deselected`; `drift check:
  CLEAN (byte-identical within D8 scope)`.
- `uv run mypy conformance/`, `ruff check`, `ruff format --check`, and
  `interrogate` pass.
- `just conformance-smoke` → **PASS**: control clean (0 failing), and
  all 14 sabotage patches caught, S12 among them at its new location.
  This refreshes the committed `conformance/smoke/last-run.json`, which
  a full run writes and a partial one does not. The two previous
  re-pins left it alone because their runs stopped on a patch that no
  longer applied.

Note on the first smoke run of this re-pin: it reported the control as
dirty with 105 failing. That was an artifact, not a finding. The harness
builds its worktrees at `HEAD`, and the re-extracted corpus was not
committed yet, so the run replayed the `496fc50` corpus against 0.5.0
code. Run the smoke suite after the re-pin commit, never before it.

After this PR merges, the TypeScript port sets
`conformance-runner/corpus.config.json` `sourceCommit` to
`3ac854497758d84c76f0cc63e3735a0c177f2787` and runs `npm run
sync:corpus`.


## 2026-10-05 re-pin: stamp `c7906bc` → `496fc50` (release 0.4.0: saved metrics and saved behaviors)

The once-per-release re-pin for 0.4.0 (README, "When to re-pin"). The
stamp is the release commit, `496fc50ccf86100e083709c3e752eccda2e0a45f`
(PR #272). These PRs reached `main` after the `c7906bc` re-pin (#253):

- PR #263 `ci(conformance): own workflow, drift reported, re-pin once
  per release` → `aa4e414` (tooling only)
- PR #264 `refactor(query): move show-clause emission into
  metric_builders` → `b869be2`
- PR #265 `feat(metrics): list, get, and delete saved metrics and saved
  behaviors` → `faac267`
- PR #266 `feat(query): query saved metrics and saved behaviors by
  reference` → `cb8a678`
- PR #267 `feat(query): metrics over several events, funnel and
  retention metrics, formulas with operands` → `4c5604d`
- PR #269 `feat(metrics): create and update saved metrics and saved
  behaviors` → `6deea7c`
- PR #271 `test(fixtures): shorter probe entity names so conformance
  recording accepts them` → `c49fc64`
- PR #270 `fix(query): translate date and inclusive-number filters in
  query_user(where=...)` → `6d0938c`
- PR #260 `fix(types): flatten multi-level group_by in QueryResult.df`
  → `6f6c94f`
- PR #247 `fix(api-client): cap RateLimitError.retry_after at the
  one-hour rate-limit window` → `b4cf46e`
- PR #261 `fix(types): give an empty QueryResult.df the columns of a
  non-empty one` → `4500327`
- PR #272 `Release 0.4.0` → `496fc50`

PR #273 `fix(conformance): recorder fixes for the 0.4.0 re-pin` →
`7c72cbf` merged before this PR. It changes `conformance/record/` and
its tests only.

### Why `496fc50` is the honest stamp

`git diff --quiet 496fc50 origin/main -- src tests pyproject.toml
uv.lock` passes: after the release, only PR #273 reached `main`, and it
changes `conformance/` only. So `496fc50` names the exact library code
and locked dependencies that this corpus was recorded from. Interpreter
and `tool_versions` are unchanged from the committed manifest.

### Recorder fixes the first extraction needed (PR #273)

The first extraction at `496fc50` had two problems, which PR #273 fixed:

1. **Capability buckets.** The endpoint table matched `"/me"` inside
   `/metrics`, so the saved-metric wire vectors went to `auth`, and the
   saved-behavior vectors went to the `entities` fallback. New rows send
   them to the new `metrics` and `behaviors` capabilities.
2. **17 vectors that the runner could not replay:**
   - 8 tests change an object after construction (a `FunnelStep` put
     into a `Metric`'s event list, an inline cohort forced into a
     `CohortMetric`), so the constructor refuses the recorded fields.
   - 1 test passes a tuple date range to a `"was between"` filter. JSON
     has no tuple type, and the library refuses the tuple but accepts
     the list that replay passes.
   - 8 `update_metric` vectors lost stored display keys, because the
     encoder wrote every `MetricDisplay` field and the display merge
     reads which fields the caller set.

   The recorder now decodes each input once at record time. It excludes
   a capture as `unserializable_input` when the constructor refuses the
   fields, or when a rebuilt dataclass or model differs from the recorded
   value. A model that holds undeclared keys always differs, because the
   encoder does not write them. A `MetricDisplay` in input position now
   carries only its set fields, so the 8 `update_metric` vectors stay and
   replay.

The rebuild check excludes 13 tests:

- the 8 changed-object tests and the tuple date-range test;
- 3 tests in `test_workspace_metric_refs.py::TestSavedEntitiesAsQueryInputs`
  that pass a `SavedMetric` built from a server response. The model keeps
  the undeclared server keys `allow_staff_override` and `is_superadmin`,
  which the encoder does not write;
- `test_user_builders.py::TestCodedEngageSelectorCodes::test_es1_seam_raises_coded_error`.
  This vector was in the `c7906bc` corpus: its test passes a tuple
  property, and replay passed a list, which the library refuses with the
  same `ES1_PROPERTY_NOT_STRING`. It leaves the corpus here, and
  `ES1_PROPERTY_NOT_STRING` stays covered by
  `test_es1_direct_raises_coded_error`.

### Invocation

```bash
just conformance-record \
  --mp-record-date=2026-10-05 \
  --mp-record-commit=496fc50ccf86100e083709c3e752eccda2e0a45f
uv run python -m conformance.record.gen_help_vectors \
  --commit 496fc50ccf86100e083709c3e752eccda2e0a45f
uv run python -m conformance.contract.generate_contract \
  --generated-from 496fc50ccf86100e083709c3e752eccda2e0a45f
```

The other three authored generators (`gen_b0_vectors`,
`gen_replay_analyze_vectors`, `gen_replay_mobile_vectors`) produce the
committed bundles byte for byte apart from the stamp, so those bundles
keep their stamps. The contract ran after the help bundle was written.

Record run: **11,581 passed, 1 skipped, 580 deselected, 0 failed**
(9,982 → 11,581). The recorder wrote 3,709 vectors in 196 bundles, and
no stale bundle file was left behind.

### Headline counts (manifest `counts`)

| Field | `c7906bc` | `496fc50` | Δ |
|---|---:|---:|---:|
| `total` (extracted) | 3,237 | 3,709 | +472 |
| `by_kind.builder` / `wire` / `validation-error` | 1,894 / 1,278 / 65 | 2,150 / 1,468 / 91 | +256 / +190 / +26 |
| `with_setup` | 121 | 139 | +18 |
| bundles (extracted) | 171 | 196 | +25 |
| authored bundle files | 17 | 17 | 0 |
| authored vectors | 417 | 417 | 0 |

By capability: `metrics` 0 → 126 and `behaviors` 0 → 42 are new;
`bookmarks` +64, `validation` +87, `engage` +78, `funnels` +21,
`retention` +15, `filters` +14, `discovery` +11, `entities` +5,
`pagination` +5, `cohorts` +3, `streaming` +1; the other capabilities do
not change.

Exclusions: `no_seam_hit` 4,151 → 4,998 (+847), `wire_call_no_transport`
787 → 863 (+76), `cli` 641 → 713 (+72), `hypothesis` 591 → 644 (+53),
`unserializable_input` 22 → 35 (+13, the rebuild check above),
`uncoded_raise` 50 → 51 (+1). The other buckets do not change. The new
offline tests, CLI tests, and property tests of the 0.4.0 PRs account
for the growth.

### What changed

- **25 new extracted bundles.** `metrics/` and `behaviors/` (4 bundles
  each) hold the saved metric and saved behavior client, workspace, and
  recorded-response vectors. 17 more bundles under `bookmarks/`,
  `cohorts/`, `entities/`, `filters/`, `funnels/`, `retention/`, and
  `validation/` hold the inline metric, metric reference, and metric
  builder vectors of #264, #266, #267, and #269.
- **Existing bundles with new or changed vectors:**
  - `engage/test_user_builders.jsonl`: +79 from #270 (date and
    inclusive-number filters, ES codes), −1 (the `ES1` seam vector above).
  - `discovery/test_api_client.jsonl`: +11, from #265 (the error text
    falls back to the `message` key) and #247 (the `retry_after` cap).
  - `pagination/test_pagination.jsonl` +5, `entities/test_api_client.jsonl`
    +2, `streaming/test_api_client.jsonl` +1: the #247 `retry_after` cap.
  - `bookmarks/test_query_params.jsonl` (3),
    `bookmarks/test_build_cohort_params.jsonl` (1), and
    `bookmarks/test_workspace_cohort.jsonl` (1): a `Formula` input now
    encodes the new `metrics` field (`null` here), from #267.
- **Authored `help/reference.jsonl`:** the two `help.match_domain` error
  vectors list two new domains, "saved metrics" and "saved behaviors".
- **Contract:**
  - `error-codes.json`: the coded guard registry grows from 126 to 164
    codes, and the twin codes from 9 to 14.
  - `literal-aliases.json`: 39 → 41 aliases (`WarehouseAggregation`,
    `WarehouseSyncInterval`).
  - `model-coverage.json`: 126 → 135 models. The 9 new saved metric and
    saved behavior models and params all have corpus evidence.
  - `tag-universe.json`: 85 → 106 observed tags, 80 → 101 rich tags.
  - `help-registry.json`: 32 → 34 Workspace domains, 209 → 222 methods,
    24 → 26 reference hints (two for `guide/saved-metrics.md`).
  - `coverage_overrides.json`: the `CohortCreator` row is deleted. The
    saved metric vectors now carry that type, so the generator refused
    the row as stale.
- **Fuzz coverage:** `phase2-edge-coverage.json` adds 7 new guard codes
  (`FM2`–`FM5`, `FM7`, `MT3`, `MT5`), each with a `types.*` probe. The
  first probe for `types.Formula` and `types.Metric` moves to a new
  bundle that sorts first. Two new registry codes have a Phase-2 family
  prefix, but no recorded `types.*` api raises them:
  `FM6_OPERAND_ATTRIBUTION` (the saved-metric write check) and
  `MT4_INVALID_INDEX` (the `FunnelMetric` and `RetentionMetric`
  constructors, which the recorder does not register).
  `_PHASE2_CODES_WITHOUT_A_TYPES_SEAM` in
  `conformance/differential/strategies.py` lists them with these
  reasons. A row fails loudly when its code leaves the registry or gets
  a `types.*` vector.
- **Census tests** in `conformance/tests/test_generate_contract.py` move
  to the new counts above.
- **Smoke patch S05** moves to the new location of the percentile
  mapping (see Verification).
- **`api-index.json`** adds the new client and workspace methods.
- **Every other extracted bundle** changes only its `source_commit` /
  `extraction_date` stamp (163 bundle headers plus the manifest).

### Verification

- `uv run pytest conformance/tests -o addopts="" -q` → 643 passed.
- `uv run pytest conformance/runner -o addopts="" -q` → 4,126 passed
  (3,709 extracted + 417 authored).
- `just conformance-stamps` → `stamp check: CLEAN (all stamps reachable
  from main; stamp moved with content)`.
- CI drift command (re-extract to `/tmp/re-extract` with the committed
  stamps and `HYPOTHESIS_PROFILE=ci`, then `conformance.record.diff`) →
  record run `11,581 passed, 1 skipped, 580 deselected`; `drift check:
  CLEAN (byte-identical within D8 scope)`.
- `uv run mypy conformance/`, `ruff check`, `ruff format --check`, and
  `interrogate` pass.
- `just conformance-smoke` → control clean, 13 of 14 sabotage patches
  caught, and S05 an error: `git apply` refused it, because #264 moved
  the percentile-to-`custom_percentile` mapping from `workspace.py` into
  `build_metric_measurement` in `_internal/query/metric_builders.py`.
  `conformance/smoke/patches/S05.patch` now makes the same sabotage at
  the new location. `just conformance-smoke --skip-control --patches
  S05` → caught, 4 failing vectors, first
  `bookmarks/workspace.build_params/test_query_params-testpercentileparams-test_maps_to_custom_percentile`
  (the same first vector as in the committed `last-run.json`). The
  committed `last-run.json` is not rewritten, as at earlier re-pins.

After this PR merges, the TypeScript port sets
`conformance-runner/corpus.config.json` `sourceCommit` to
`496fc50ccf86100e083709c3e752eccda2e0a45f` and runs `npm run
sync:corpus`. The port does not have the 0.4.0 types yet, so the new
`metrics`, `behaviors`, and inline-metric vectors fail there until the
port catches up.

## 2026-09-23 re-pin: stamp `6b23b75` → `c7906bc` (PR #249 help conformance + PR #250 mobile analyzer vectors, with #246, #251, #252)

Step 2 of the two-step protocol (README, "Which SHA to stamp") for the
PRs squash-merged to `main` since the `6b23b75` re-pin (#245):

- PR #246 `chore(review): add Greptile config and align reviewer
  docstring guidance` → `7540fd8`
- PR #251 `Plugin overhaul: skills built on the built-in reference
  (mp help) and a plugin-owned Python environment` → `3006599`
- PR #249 `feat(conformance): help registry contract and authored help
  vectors` → `91de07b`
- PR #252 `docs(replays): scope the DOM fallback of capture detection to
  streams without a wireframe` → `0d9ede5`
- PR #250 `feat(conformance): authored analyzer vectors over mobile
  replay streams` → `c7906bcd6d7d6222fb225f5fd7e48e8ed39dd259`

This re-pin also writes, at the same stamp, the two authored bundles and the
contract artifact those library PRs deferred:
`authored/help/reference.jsonl` (157 vectors, `gen_help_vectors`),
`authored/replays/rrweb-analyze-mobile.jsonl` (17 vectors,
`gen_replay_analyze_vectors`), and `contract/help-registry.json`. With the
artifact written, `help-registry.json` leaves
`check_stamps.AWAITING_FIRST_REPIN`, which is now empty.

### Why `c7906bc` is the honest stamp

`c7906bc` is the tip of `main` and the exact `src/` + `tests/` +
`conformance/` this corpus and contract were built from.
`git log 6b23b75..c7906bc -- src tests conformance` is exactly #245 (the
previous re-pin), #246, #251, #249, #252 and #250. None of them touched
`conformance/vectors/` or `conformance/contract/`. The re-extraction
reproduces their drift findings exactly (#249's PR body names the
`no_seam_hit` finding), and nothing else moved.

### Invocation

```bash
just conformance-record \
  --mp-record-date=2026-09-23 \
  --mp-record-commit=c7906bcd6d7d6222fb225f5fd7e48e8ed39dd259
uv run python -m conformance.record.gen_help_vectors \
  --commit c7906bcd6d7d6222fb225f5fd7e48e8ed39dd259
uv run python -m conformance.record.gen_replay_analyze_vectors \
  --commit c7906bcd6d7d6222fb225f5fd7e48e8ed39dd259
uv run python -m conformance.contract.generate_contract \
  --generated-from c7906bcd6d7d6222fb225f5fd7e48e8ed39dd259
```

The contract ran after both bundles were written, so `tag-universe.json`
and `model-coverage.json` scan the final corpus. Interpreter and
`tool_versions` are unchanged from the committed manifest. Record run:
**9,982 passed, 1 skipped, 563 deselected, 0 failed** (9,853 → 9,982).
The recorder wrote 3,237 vectors in 171 bundles, and no stale bundle file
was left behind.

### Headline counts (manifest `counts`)

| Field | `6b23b75` | `c7906bc` | Δ |
|---|---:|---:|---:|
| `total` (extracted) | 3,237 | 3,237 | 0 |
| `by_kind.builder` / `wire` / `validation-error` | 1,894 / 1,278 / 65 | 1,894 / 1,278 / 65 | 0 |
| `with_setup` | 121 | 121 | 0 |
| bundles (extracted) | 171 | 171 | 0 |
| authored bundle files | 15 | 17 | +2 |
| authored vectors | 243 | 417 | +174 |

Exclusions: `no_seam_hit` 4,022 → 4,151 (+129). Of these, +122 are #251's offline tests (collected items 10,390 → 10,512 under `pytest tests --collect-only`; 8,620 → 8,674 test functions, net +54, expanded by parametrization) and +7
are #249's (4 in `tests/unit/help/test_render.py`, 3 in `test_search.py`).
None of them reaches a recording seam. #246 and #252 changed no test
count, and #250 added only `conformance/tests/`, which the record run does
not collect. Every other bucket is unchanged.

### What changed

- **New authored bundle `authored/help/reference.jsonl`** (157 vectors,
  capability `help`): the 13 `help.*` adapter apis from #249, covering
  parse_query, tokens, hints_for, match_domain, suggestions,
  child_suggestions, search over a supplied index (including the blank
  and negative-limit errors), render of every `HelpKind` × text/markdown/json
  from frozen `describe()` output, five markdown `code_lang: "ts"`
  vectors, render_search, render_miss, search_usage, lookup_error, and
  domain_error.
- **New authored bundle `authored/replays/rrweb-analyze-mobile.jsonl`**
  (17 `rrweb_analyzer.analyze` vectors from #250): the nine mobile
  fixtures (two trimmed to prefixes), the synthetic gesture stream, and
  seven synthetic scale streams. Those cover scale 0.5, 2.0 and 1.25, the
  1.05 / 0.95 tolerance boundary, an in-tolerance raw case, and
  round-half-to-even on scaled bounds. Floats keep their `1.0` spelling.
- **New contract artifact `contract/help-registry.json`**
  (`schema_version` 1): Workspace domains (32 / 209 methods), properties,
  hint rules (24, docs paths) with the worked `hint_urls`, `alias_docs`
  (43), the Python inventory (`exports` 301, `workspace_members` 214),
  parameter tables (`signatures`, 675 callables), grammar and usage
  strings, `llms_url`, the `search_index` rules, the kind vocabularies,
  and the layout constants.
- **Contract**: `error-codes.json`, `literal-aliases.json`,
  `model-coverage.json` and `tag-universe.json` change `generated_from`
  only.
- **`api-index.json`**: unchanged, byte for byte.
- **Every other file** under `conformance/vectors/` changes only its
  `source_commit` / `extraction_date` stamp (171 bundle headers plus the
  manifest).

### Verification

- `uv run pytest conformance/tests -o addopts="" -q` → 617 passed (the
  generator-equals-bundle checks for both new bundles now run instead of
  skipping).
- `uv run pytest conformance/runner -o addopts="" -q` → 3,654 passed
  (3,480 + 157 help + 17 analyzer).
- `just conformance-stamps` → `stamp check: CLEAN (all stamps reachable
  from main; stamp moved with content)`.
- CI drift command (re-extract to `/tmp/re-extract` with the committed
  stamps, then `conformance.record.diff`) → record run `9,982 passed, 1
  skipped, 563 deselected`; `drift check: CLEAN (byte-identical within D8
  scope)`.
- `just conformance-smoke` → `smoke result: PASS` (control clean; 14 sabotage patches, all caught).
- `just check` → exit 0; `9,955 passed, 1 skipped, 563 deselected`; coverage 93.71%; `617 passed`; `3,654 passed`; stamp check CLEAN; build ok.

After this PR merges, the TypeScript port sets
`conformance-runner/corpus.config.json` `sourceCommit` to
`c7906bcd6d7d6222fb225f5fd7e48e8ed39dd259` and runs `npm run sync:corpus`.

## 2026-09-22 re-pin: stamp `0dde506` → `6b23b75` (PR #241 built-in API reference + PR #244 mobile session replays)

Step 2 of the two-step protocol (README, "Which SHA to stamp") for two
library PRs squash-merged to `main` on 2026-09-22:

- PR #241 `feat(help): built-in API reference — mp.help(), mp.reference,
  and mp help (0.3.0)` → `7363c27c321ab12be481eca03bdd17b47c151251`
- PR #244 `feat(replays): mobile and screenshot session replays — iOS,
  Android, React Native, Flutter` → `6b23b75adcff90c04886be3b3e5f5155f2afe1e9`

One re-pin covers both PRs: `main` did not move after #244 merged, so
`6b23b75` is the exact `src/` + `tests/` this corpus was extracted from,
and `git log 0dde506..6b23b75 -- src tests conformance` is exactly #237
(the previous re-pin, `conformance/` only), #232 (0.2.3 version bump),
#241, and #244.

This re-pin also ships the authored bundle PR #244 asked for, in its own
commit: `conformance/vectors/authored/replays/rrweb-mobile.jsonl` (23
vectors for `Replay.capture`, `Replay.has_wireframes`,
`Replay.screen_path()`, `ReplayBundle.rage_taps()`), written by
`conformance.record.gen_replay_mobile_vectors --commit 6b23b75…`. An
authored bundle is exempt from rule 2 but not from rule 1, so it carries
the same reachable stamp.

### Why `6b23b75` is the honest stamp

Both PRs landed `src/` + `tests/` and left `conformance/vectors/` and
`conformance/contract/` untouched, so each went red on the drift step as
flagged in its body. #241 recorded no new vectors (the help system is
offline and its 1,634 tests hit no seam: `no_seam_hit` grows by 1,616 and
`cli` by 46 below); its whole footprint is the contract census (two new
exception classes, one new Literal alias) and the manifest exclusion
counts. #244's footprint is 4 new `replays` wire vectors, one renamed
vector, and one `api-index` field. The re-extraction below reproduces
both PRs' drift findings exactly; nothing else moved.

### Invocation

```bash
uv run python -m conformance.record.gen_replay_mobile_vectors \
  --commit 6b23b75adcff90c04886be3b3e5f5155f2afe1e9
just conformance-record \
  --mp-record-date=2026-09-22 \
  --mp-record-commit=6b23b75adcff90c04886be3b3e5f5155f2afe1e9
uv run python -m conformance.contract.generate_contract \
  --generated-from 6b23b75adcff90c04886be3b3e5f5155f2afe1e9
```

Interpreter and `tool_versions` unchanged from the committed manifest
(Python 3.14.6, httpx 0.28.1, hypothesis 6.151.13, pydantic 2.13.3).
Record run: **9,853 passed, 1 skipped, 563 deselected, 0 failed**
(7,939 → 9,853: the help suites under `tests/unit/help/` and
`tests/unit/cli/test_help_cli.py` from #241, and the mobile replay tests
from #244). The recorder wrote 3,237 vectors in 171 bundles; no stale
bundle file was left behind (171 extracted bundles before and after).

### Headline counts (manifest `counts`)

| Field | `0dde506` | `6b23b75` | Δ |
|---|---:|---:|---:|
| `total` | 3,233 | 3,237 | +4 |
| `by_kind.builder` | 1,894 | 1,894 | 0 |
| `by_kind.wire` | 1,274 | 1,278 | +4 |
| `by_kind.validation-error` | 65 | 65 | 0 |
| `by_capability.replays` | 103 | 107 | +4 |
| `with_setup` | 121 | 121 | 0 |
| bundles (extracted) | 171 | 171 | 0 |
| bundles (authored) | 8 | 9 | +1 |

Exclusions moved: `cli` 595 → 641, `hypothesis` 563 → 591,
`no_seam_hit` 2,406 → 4,022, `wire_call_no_transport` 784 → 787. Every
other bucket is unchanged (`env_base_url_override` 31, `uncoded_raise` 50).

### What changed

- **`replays/test_replays_service.jsonl`** (8 → 12 vectors). Four new
  `replays.fetch_files` wire vectors from #244's `TestDamagedFiles` (1) and
  `TestFormatCheckOnFirstDict` (3). One vector renamed because #244 renamed
  its test class: `…-testmobilereplaydetection-test_non_rrweb_first_event_raises_unsupported_format`
  → `…-testnonrrwebdetection-test_non_rrweb_first_event_raises_unsupported_format`;
  its body is unchanged. This is the `vector_only_in_candidate` +
  `vector_only_in_committed` pair #244's drift run reported.
- **`api-index.json`**: one key changed, `types.ReplayBundle`, whose
  `kwonly` list gains `_screens_df_cache` (#244's `screens_df` cache
  field). Key count 406 → 406; no key added or removed.
- **Contract**: `error-codes.json` `exception_classes` and `default_codes`
  34 → 36 (`HelpLookupError` with code `HELP_NOT_FOUND`, `HelpDomainError`
  with code `HELP_BAD_DOMAIN`); `literal-aliases.json` `literal_aliases`
  38 → 39 (`HelpDomainReason`). `coded_guard_registry` (126),
  `coded_guard_twin_codes` (9), `enums` (8), `newtypes` (4),
  `model-coverage.json`, and `tag-universe.json` change `generated_from`
  only. The census pins in `conformance/tests/test_generate_contract.py`
  were already moved to 36 / 39 in #241, so the committed artifacts now
  agree with the pins.
- **Every other file** under `conformance/vectors/` changes only its
  `source_commit` / `extraction_date` stamp (170 bundle headers plus the
  manifest).

### Verification

- `uv run pytest conformance/tests -o addopts="" -q` → 573 passed.
- `uv run pytest conformance/runner -o addopts="" -q` → 3,480 passed
  (3,453 + 23 authored + 4 extracted).
- `just conformance-stamps` → `stamp check: CLEAN (all stamps reachable
  from main; stamp moved with content)`.
- CI drift command (re-extract to `/tmp/re-extract` with the committed
  stamps, then `conformance.record.diff`) → record run `9,853 passed, 1 skipped, 563 deselected`; `drift check: CLEAN (byte-identical within D8 scope)`.
- `just conformance-smoke` → `smoke result: PASS` (14 sabotage patches, all caught).
- `just check` → exit 0; `9,826 passed, 1 skipped, 563 deselected`; coverage 93.70%; `573 passed`; `3,480 passed`; stamp check CLEAN; build ok.

After this PR merges, the TypeScript port sets
`conformance-runner/corpus.config.json` `sourceCommit` to
`6b23b75adcff90c04886be3b3e5f5155f2afe1e9` and runs `npm run sync:corpus`
(TS twins: AIE-1029 for #241, and the #244 twin).

## 2026-09-11 re-pin: stamp `b61b94c` → `0dde506` (PR #235 `MP_API_BASE_URL` + PR #236 `Filter` operator validation)

Step 2 of the two-step protocol (README, "Which SHA to stamp") for two
library PRs squash-merged to `main` on 2026-09-11:

- PR #235 `feat(api-client): MP_API_BASE_URL routes every API family at one
  alternate host` → `c93b00cd8c3a6bbd4833ba6f9be38d086b19f01d`
- PR #236 `fix(types): validate Filter operator on direct construction and
  accept factory-method aliases` → `0dde50608a6af026e94cdb75bacbcebe5ce105db`

PR #234 (`2034a7a`, FrequencyFilter docs) sits between them and records
nothing. One re-pin covers both PRs: `main` did not move after #236
merged, so `0dde506` is the exact `src/` + `tests/` this corpus was
extracted from, and `git log b61b94c..0dde506 -- src tests conformance`
is exactly #233 (the previous re-pin, `conformance/` only), #234, #235,
#236.

This re-pin also ships one recorder change (same PR, separate commit):
the `env_base_url_override` exclusion bucket described under "What
changed". Without it the re-extraction produced 30 unreplayable vectors.

### Why `0dde506` is the honest stamp

Both PRs landed `src/` + `tests/` (plus, for #236, recorder tooling in
`conformance/record/codecs.py` and `conformance/differential/strategies.py`)
and left `conformance/vectors/` and `conformance/contract/` untouched, so
each went red on the drift step as flagged in its body: #235 with 9
findings (7 `bundle_only_in_candidate`, `api_index_differs`,
`manifest_differs`), #236 with 97 findings (93 `vector_only_in_candidate`,
2 `bundle_header_differs`, 1 `vector_bytes_differ`, `manifest_differs`).
The re-extraction below reproduces #236's findings exactly. Of #235's 7
candidate bundles it keeps 2 (the 4 vectors recorded with the override
UNSET) and routes the other 26 vectors, plus 5 override tests that never
reached the transport, into the new exclusion bucket; the
`api_index_differs` finding disappears with them (see "api-index").

### Invocation

```bash
just conformance-record \
  --mp-record-date=2026-09-11 \
  --mp-record-commit=0dde50608a6af026e94cdb75bacbcebe5ce105db
uv run python -m conformance.contract.generate_contract \
  --generated-from 0dde50608a6af026e94cdb75bacbcebe5ce105db
```

Interpreter and `tool_versions` unchanged from the committed manifest
(Python 3.14.6, httpx 0.28.1, hypothesis 6.151.13, pydantic 2.13.3).
Record run: **7,939 passed, 1 skipped, 563 deselected, 0 failed**
(7,713 → 7,939: the tests #235 added in
`tests/unit/test_api_base_url_override.py`,
`tests/unit/test_api_base_url_override_pbt.py`, `tests/unit/test_region_probe.py`
and #236 added in `tests/unit/test_query_types.py`,
`tests/unit/test_query_pbt.py`, `tests/unit/test_segfilter.py`).

The recorder does not delete stale bundle files. The first, pre-fix
extraction in this worktree had written seven
`*/test_api_base_url_override.jsonl` bundles; the five the fixed
recorder no longer produces (`bookmarks`, `entities`, `funnels`,
`retention`, `streaming`) were removed by hand as leftover output, not
as a vector edit — the drift check's bidirectional bundle-path set
comparison is what proves the committed tree equals the recorder's.

### What changed

**PR #235 — new exclusion bucket `env_base_url_override` (31 nodeids),
2 new bundles, 4 new `wire` vectors.** The override tests run the
`MixpanelAPIClient` / `Workspace` facade under
`MP_API_BASE_URL=http://127.0.0.1:8080` (or `MP_APP_BASE_URL`) set with
`monkeypatch.setenv` inside the test body, through `httpx.MockTransport`.
The library reads both variables per request, so the recorded request
URLs carried the override prefixes (`/api/query`, `/api/2.0`,
`/api/query/engage`, `/api/app`) on the loopback host. The runner replays
without that environment and builds the live per-region hosts, so 26 of
the 30 vectors the unfixed recorder emitted failed `just conformance`
(the other 4 are the UNSET-path controls below). Vectors are never
hand-edited; the fix is recorder-side:

- `conformance/record/plugin.py` reads `MP_API_BASE_URL` /
  `MP_APP_BASE_URL` from `os.environ` at every entry-call open and every
  transport interaction (not at setup — the tests set them mid-body) and
  flags `TestCapture.env_base_url_override`.
- `conformance/record/emit.py::_classify_capture` routes a flagged test
  to `exclusions.add("env_base_url_override", nodeid)` before the
  builder/wire emit branches; the bucket is in `_DETAILED_EXCLUSIONS`, so
  the 31 nodeids are listed in `manifest.exclusion_details`.

All 31 are in `tests/unit/test_api_base_url_override.py`:
`TestWorkspaceFacadeHitsOverride` 9, `TestPrefixCollisionConfigs` 6,
`TestBuildUrlUnderOverride` 5, `TestClientRequestsHitOverride` 5,
`TestTimeoutSelectionUnderOverride` 3, `TestWorkspaceIdInjectionUnderOverride` 3.
26 of them had emitted the failing `wire` vectors; the other 5 had
landed in `wire_call_no_transport` (entry call ran, request never built)
and now classify by the environment they ran under instead. The
Hypothesis file `test_api_base_url_override_pbt.py` was already excluded
as `hypothesis`; the `test_region_probe.py` override cases hit no
registry seam and stay in `no_seam_hit`.

The 4 kept vectors are the tests that assert the override is INERT when
unset, so they record live hosts and replay cleanly:

| New bundle | Vectors | Source tests |
|---|---:|---|
| `discovery/test_api_base_url_override.jsonl` | 3 | `TestUnsetIsLive::test_query_url_matches_live_region[us|eu|in]` (`api_client.get_events` on `https://mixpanel.com` / `eu.` / `in.`) |
| `engage/test_api_base_url_override.jsonl` | 1 | `TestPrefixCollisionConfigs::test_live_engage_request_still_carries_workspace_id` (`api_client.engage_stats`) |

**PR #236 — 93 new `builder` vectors and 1 changed vector**, all in the
`filters` capability:

- `filters/test_query_types.jsonl`: +87 `bookmark_builders.build_filter_entry`
  vectors — 54 positional-alias-vs-factory byte-for-byte pairs
  (`TestFilterUnchecked::test_positional_alias_reproduces_factory_byte_for_byte`),
  20 boolean `equals` / `does not equal` → `true` / `false` collapse cases,
  9 bug-report rows (`greater_than`, `is_set`, boolean `equals` + `True`),
  and 4 inline-custom-property / guard-ordering cases.
- `filters/test_segfilter.jsonl`: +6 `segfilter.build_segfilter_entry`
  vectors (3 × `between` → `is between`, 3 × `is equal to` → `equals`,
  each asserting the same `><` / `==` output as the canonical spelling).
- **1 changed vector:**
  `filters/segfilter.build_segfilter_entry/test_segfilter-testsegfilternumberoperators-test_is_equal_to_number`
  now records `_operator: "equals"` where it recorded `"is equal to"`.
  `Filter.__post_init__` normalizes the legacy segfilter-only spelling at
  construction, so the recorded *input* moved; the output (`==`) did not.
  This is the only pre-existing vector body that changed (flagged in
  #236's Follow-ups).

### api-index

Unchanged: no key added, removed, or altered. With the override tests
excluded, the eight `workspace.*` keys they were the first to record
(`workspace.events`, `workspace.funnel`, `workspace.query`,
`workspace.query_funnel`, `workspace.query_retention`,
`workspace.query_user`, `workspace.retention`, `workspace.stream_events`)
are not added, and `api_client.request` / `api_client.app_request` keep
`capability: "entities"` — the unfixed extraction had flipped them to
`discovery` because `discovery/test_api_base_url_override.jsonl` sorted
before the first `entities` bundle hitting those seams (D4.4 first-vector
rule). The surviving `discovery` bundle only touches
`api_client.get_events`, which already carried `discovery`.

### Headline counts (manifest `counts`)

| Field | `b61b94c` | `0dde506` | Δ |
|---|---:|---:|---:|
| `total` | 3,136 | 3,233 | +97 |
| `by_kind.builder` | 1,801 | 1,894 | +93 |
| `by_kind.wire` | 1,270 | 1,274 | +4 |
| `by_kind.validation-error` | 65 | 65 | 0 |
| `by_capability.discovery` | 95 | 98 | +3 |
| `by_capability.engage` | 237 | 238 | +1 |
| `by_capability.filters` | 191 | 284 | +93 |
| `with_setup` | 121 | 121 | 0 |
| bundles (extracted) | 169 | 171 | +2 |

Every other `by_capability` entry is unchanged.

Exclusion buckets that moved: `cli` 594 → 595, `hypothesis` 550 → 563,
`no_seam_hit` 2,362 → 2,406, `wire_call_no_transport` 783 → 784, and two
buckets that were empty and are now populated:
**`env_base_url_override` 0 → 31** (above) and **`uncoded_raise` 0 → 50**.
All 50 are `tests/unit/test_query_types.py::TestFilterDirectConstruction`
cases that expect the plain `ValueError` from `Filter.__post_init__`.
That guard is deliberately uncoded (#236: the contract pins the
coded-guard registry at 126 entries), so the recorder logs these on the
D4.3 worklist instead of recording `validation-error` vectors. Giving the
constructor guard a code and recording that family is an open follow-up.

### Contract artifacts

`conformance/contract/*.json`: 4 files, one line each. `error-codes.json`,
`literal-aliases.json`, and `model-coverage.json` change `generated_from`
only (content with that key removed is identical to the `b61b94c`
artifacts); `FilterOperatorInput` (new in `_literal_types.py`) is not
exported in `__all__`, so the literal-alias count is unchanged.
`tag-universe.json` also moves three per-tag vector counts, all from the
new `filters` vectors: `Filter` 409 → 501, `InlineCustomProperty` 35 → 36,
`PropertyInput` 45 → 46. No tag was added or removed. (The unfixed
extraction had also moved `datetime` 71 → 72 via an override
`stream_events` vector; that vector is now excluded.)

### Determinism / drift proof

Re-extraction into `/tmp/re-extract-repin` with the new committed stamps
injected (the exact CI command; record run again 7,939 passed, 1 skipped,
563 deselected), then
`uv run python -m conformance.record.diff /tmp/re-extract-repin conformance/vectors`:
`drift check: CLEAN (byte-identical within D8 scope)`, exit 0.
`just conformance-stamps` (rules 1 + 2):
`stamp check: CLEAN (all stamps reachable from main; stamp moved with content)`.
`just conformance-smoke` (D9 deliberate-break suite): `smoke result: PASS`.
`uv run pytest conformance/runner`: 3,453 passed, 0 failed (3,233
extracted + authored + enums; the pre-fix corpus ran 3,479 with 26 failed).

### New stamps

| Stamp | Value |
|---|---|
| `manifest.source_commit` (+ 171 `$bundle.source_commit`) | `0dde50608a6af026e94cdb75bacbcebe5ce105db` |
| `manifest.extraction_date` | `2026-09-11` |
| `contract/*.json` `generated_from` (4 artifacts) | `0dde50608a6af026e94cdb75bacbcebe5ce105db` |

After this merges, the TS port re-pins `corpus.config.json`
`sourceCommit` to `0dde506…` and runs `npm run sync:corpus`. If its
manifest schema enumerates exclusion bucket names, it must add
`env_base_url_override`.

## 2026-09-11 re-pin: stamp `c9991d1` → `b61b94c` (PR #225 `limit=` + `run_*_params`)

Step 2 of the two-step protocol (README, "Which SHA to stamp") for PR #225
(`add limit param to query methods, plus run_*_params`), squash-merged to
`main` as `b61b94c0204597930439ddc170219547d6095586` on 2026-09-11.

### Why `b61b94c` is the honest stamp

PR #225 landed `src/` + `tests/` only and left `conformance/vectors/` and
`conformance/contract/` untouched, so its `conformance` check went red on
the drift step with 5 `bundle_only_in_candidate` findings + 1
`manifest_differs` finding (expected, and flagged on the PR). `main` moved
past `b61b94c` before this re-pin (dependabot bumps #226–#229), but
`git diff --stat b61b94c origin/main -- src tests conformance` is empty,
so the extraction below ran against exactly the `src/` at `b61b94c`.

### Invocation

```bash
just conformance-record \
  --mp-record-date=2026-09-11 \
  --mp-record-commit=b61b94c0204597930439ddc170219547d6095586
uv run python -m conformance.contract.generate_contract \
  --generated-from b61b94c0204597930439ddc170219547d6095586
```

Interpreter and `tool_versions` unchanged from the committed manifest
(Python 3.14.6, httpx 0.28.1, hypothesis 6.151.13, pydantic 2.13.3).
Record run: **7,713 passed, 1 skipped, 563 deselected, 0 failed**
(7,647 → 7,713: the 66 tests PR #225 added in
`tests/unit/test_query_limit.py` and
`tests/unit/test_run_flow_user_params.py`).

### What changed — purely additive

5 new bundles, 16 new vectors, all `builder` kind. No committed bundle
body changed: `git diff --numstat conformance/vectors/` is one line
in/one line out for every pre-existing file (the `$bundle.source_commit`
header), so no recorded request body moved. The default (`limit=None` →
`3000`) path is byte-identical to the `c9991d1` corpus.

| New bundle | Vectors |
|---|---:|
| `bookmarks/test_query_limit.jsonl` | 2 |
| `funnels/test_query_limit.jsonl` | 1 |
| `retention/test_query_limit.jsonl` | 1 |
| `engage/test_run_flow_user_params.jsonl` | 4 |
| `flows/test_run_flow_user_params.jsonl` | 8 |

### Headline counts (manifest `counts`)

| Field | `c9991d1` | `b61b94c` | Δ |
|---|---:|---:|---:|
| `total` | 3,120 | 3,136 | +16 |
| `by_kind.builder` | 1,785 | 1,801 | +16 |
| `by_kind.wire` | 1,270 | 1,270 | 0 |
| `by_kind.validation-error` | 65 | 65 | 0 |
| `by_capability.bookmarks` | 442 | 444 | +2 |
| `by_capability.engage` | 233 | 237 | +4 |
| `by_capability.flows` | 64 | 72 | +8 |
| `by_capability.funnels` | 152 | 153 | +1 |
| `by_capability.retention` | 81 | 82 | +1 |
| `with_setup` | 121 | 121 | 0 |
| bundles (extracted) | 164 | 169 | +5 |

Exclusion buckets that moved (the rest of the new tests): `no_seam_hit`
2,337 → 2,362 (+25), `wire_call_no_transport` 742 → 783 (+41). Every
other bucket is unchanged.

### Contract artifacts

`conformance/contract/*.json`: 4 files, one line each, `generated_from`
only. No new tagged type, error code, or literal alias — the content with
that key deleted is identical to the `c9991d1` artifacts.

### Determinism / drift proof

Re-extraction into `/tmp/re-extract` with the new committed stamps
injected (the exact CI command), then
`uv run python -m conformance.record.diff /tmp/re-extract conformance/vectors`:
`drift check: CLEAN (byte-identical within D8 scope)`, exit 0.
`just conformance-stamps` (rules 1 + 2): pass.

### New stamps

| Stamp | Value |
|---|---|
| `manifest.source_commit` (+ 169 `$bundle.source_commit`) | `b61b94c0204597930439ddc170219547d6095586` |
| `manifest.extraction_date` | `2026-09-11` |
| `contract/*.json` `generated_from` (4 artifacts) | `b61b94c0204597930439ddc170219547d6095586` |

After this merges, the TS port re-pins `corpus.config.json`
`sourceCommit` to `b61b94c…` and runs `npm run sync:corpus`.

## 2026-09 re-pin: stamp `390c6e7f` → `c9991d1` (PR #223 provenance repair)

### What was wrong

1. **PR #223 (`c9991d1`, report links) re-used the previous stamps.** It
   added 68 extracted vectors and 7 new bundles (3,052 → 3,120) and
   regenerated the contract artifacts, but kept `manifest.source_commit`
   `390c6e7fe79485d3844c75af78fb5fe90142af68` and `extraction_date`
   `2026-08-21` from the PR #215 corpus. The TS sync
   (`scripts/sync-corpus.sh`, keyed on `manifest.source_commit`) therefore
   accepted new content under the old pin with no pin bump, and a reader
   who checks out `390c6e7f` finds neither the report-links code nor the
   report-links bundles. The regenerated contract artifacts were stamped
   `generated_from` `4504f3e3d25749768b053ccfd46a07302d3fc5c4`, which is
   the "[Spec Kit] Add tasks" commit on the PR #223 branch — BEFORE the
   implementation (`git diff --stat 4504f3e3 14420ca6 -- src/`: 14 files,
   +3,023/−17), so that stamp did not name the scanned code either.
2. **Systemic: no stamp in the corpus was reachable from `main`.**
   `git merge-base --is-ancestor <sha> main` fails for `390c6e7f` (the
   pre-squash PR #215 branch tip; `main` has the squash `6f26131`),
   `4504f3e3` (PR #223 branch; `main` has the squash `c9991d1`),
   `52696743` (9 authored bundles) and `b5c1369` (1 authored bundle).
   The repo squash-merges, so "the branch HEAD when I ran extraction"
   yields SHAs that survive only in local reflogs. The D8 drift check
   cannot catch any of this because it injects the committed stamps back
   into the re-extraction.

### Why `c9991d1` is the honest stamp

`c9991d1eed03fec1830b6e460091724b9263b8aa` is the squash of PR #223 on
`main`. Its tree is byte-identical to the PR head `14420ca6` (whole-tree
`git diff 14420ca6 c9991d1` is empty), so its `src/` is exactly the code
the committed vectors were extracted from. The re-extraction below is the
proof.

### Invocation

```bash
just conformance-record \
  --mp-record-date=2026-09-03 \
  --mp-record-commit=c9991d1eed03fec1830b6e460091724b9263b8aa
uv run python -m conformance.contract.generate_contract \
  --generated-from c9991d1eed03fec1830b6e460091724b9263b8aa
```

Interpreter and `tool_versions` matched the committed manifest exactly
(Python 3.14.6, httpx 0.28.1, hypothesis 6.151.13, pydantic 2.13.3).
Record run: **7,647 passed, 1 skipped, 563 deselected, 0 failed**.

### Vector bodies are byte-identical

`git diff --stat conformance/vectors/`: **165 files changed, 165
insertions(+), 165 deletions(-)** — one line per file, every file inside
the extracted scope. The 165 = `manifest.json` (`source_commit` +
`extraction_date` only; the manifest with both keys deleted is identical
to the committed one under `jq -S`) + the `$bundle` header of each of the
164 extracted bundles (header with `source_commit` deleted, and every
body line, byte-identical — checked programmatically over all 164).
`conformance/contract/`: 4 files, one line each, `generated_from` only
(content with the key deleted identical under `jq -S`). Counts unchanged:
3,120 extracted (builder 1,785 / validation-error 65 / wire 1,270),
164 bundles.

`authored/**` and `enums/**` are untouched by design: record mode never
emits them, and their `52696743` / `b5c1369` stamps are authored-time
provenance for hand-written artifacts. They stay as-is and are carried by
the `LEGACY_AUTHORED_STAMPS` allowlist in `check_stamps.py`; a NEW
authored bundle must use a `main`-reachable stamp.

### Determinism / drift proof

Re-extraction into `/tmp/re-extract` with the NEW committed stamps
injected (the exact CI command), then
`uv run python -m conformance.record.diff /tmp/re-extract conformance/vectors`:
`drift check: CLEAN (byte-identical within D8 scope)`, exit 0.

### New stamps

| Stamp | Value |
|---|---|
| `manifest.source_commit` (+ 164 `$bundle.source_commit`) | `c9991d1eed03fec1830b6e460091724b9263b8aa` |
| `manifest.extraction_date` | `2026-09-03` |
| `contract/*.json` `generated_from` (4 artifacts) | `c9991d1eed03fec1830b6e460091724b9263b8aa` |

### Rule going forward (enforced in CI)

`conformance/record/check_stamps.py` runs in the `conformance` job before
the drift check (`just conformance-stamps` locally): (1) every
`source_commit` / `generated_from` must be a 40-hex SHA reachable from
`origin/main` (authored bundles exempt only via the explicit legacy
allowlist); (2) on pull requests, in-scope corpus content may not change
without `manifest.source_commit` changing. Because a commit cannot carry
its own SHA, vector changes follow the two-step protocol — library PR
first without vector changes, then a re-pin PR stamped with the library
PR's squash SHA — documented under "Which SHA to stamp" in `README.md`.
On the `c9991d1` tree as merged, the guard reports 169 reachability
findings (manifest + 164 bundles + 4 contract artifacts) and, against the
previous `main` tip `6f26131`, 1 stamp-not-moved finding; on the repaired
tree it is clean. The TS port re-pins `corpus.config.json` →
`c9991d1eed03fec1830b6e460091724b9263b8aa` after this merges.

## P2-1 re-extraction (2026-08-15) — Phase-2 recorder-coverage closure

### Invocation

```bash
uv run python -m pytest tests -p conformance.record.plugin \
  --mp-record-vectors=conformance/vectors \
  --mp-record-date=2026-08-15 \
  --mp-record-commit=0cc33b0ecc750acbe4929408d00542db9d555d2a \
  -o addopts="" -m "not live" conformance/tests/test_coverage_cases.py -q
```

The trailing path comes from `conformance/record/exclusions.args` (now an
INCLUSION selector — see README): `tests/` is frozen during Phase 2, so the
P2-1 coverage-closure cases live in `conformance/tests/test_coverage_cases.py`
and join the record run through the existing `$(cat exclusions.args)` seam in
both the justfile recipe and the CI drift step (no invocation change needed).
The stamped commit is the `ts-port/phase2-contract-support` code-half commit
(registry additions + coverage cases + contract generator), per the AD-6
precedent. Record run: **7,143 passed, 1 skipped, 556 deselected, 0 failed**
under the D1.4 freeze (+27 collected: the new coverage-case tests).

### Headline counts (manifest `counts`)

| Metric | AD-6 baseline | P2-1 actual | Delta |
|---|---|---|---|
| **Extracted vectors (manifest total)** | 3,007 | **3,031** | +24 |
| `builder` | 1,744 | 1,768 | +24 |
| `validation-error` | 65 | 65 | 0 |
| `wire` | 1,198 | 1,198 | 0 |
| Bundles | 154 | 157 | +3 |

New bundles: `funnels/test_coverage_cases.jsonl`,
`retention/test_coverage_cases.jsonl`, `cohorts/test_coverage_cases.jsonl`.

### Vector-id churn vs the AD-6 corpus (honest diff)

**25 added, 1 removed, 3,006 shared.** Added, by `call.api`:
`types.CohortCriteria.did_not_do_event` 10, `types.FunnelStep` 6 (4 from the
coverage cases + 2 from pre-existing `tests/test_validation_funnel.py`
constructions whose EV1 raises were previously invisible — the seam did not
exist), `types.RetentionEvent` 4, `types.CohortCriteria.property_is_set` 3
(2 coverage cases + 1 RESEATED vector — see below),
`types.CohortCriteria.property_is_not_set` 2. The 1 removed id is
`cohorts/types.cohortcriteria.has_property/test_cohort_definition-...-test_cd7_property_is_set_empty_name`:
that test calls `property_is_set("")`, which previously recorded under the
inner `has_property` seam; with `property_is_set` registered, the OUTER seam
now owns the vector (re-entrancy guard) under its own `call.api` — the
logical contract persists under the corrected name.

`conformance/vectors/api-index.json` now carries **44 `types.*` entries**
(39 + the 5 P2-1 closures), the Phase-2 design C10/P2-1 done-criterion.

### Determinism / drift proof

Full re-extraction into `/tmp/re-extract` with identical injected stamps,
then `uv run python -m conformance.record.diff /tmp/re-extract
conformance/vectors`: byte-clean in both directions (exit 0). Corpus runner
at this commit: **3,179/3,179 passed** (3,031 extracted + 148 authored).

### Contract artifacts (P2-1, same commit family)

`conformance/contract/{error-codes,literal-aliases,tag-universe,model-coverage}.json`
were generated AFTER this extraction with
`--generated-from 0cc33b0ecc750acbe4929408d00542db9d555d2a`; re-runs are
byte-identical (verified via `cmp` against a second run). The tag universe
(85 observed tags + zero-filled `date` built-in, 80 rich) is produced by a
JSON-aware `$type`-key walk and cross-verified in
`conformance/tests/test_generate_contract.py` against an independently
implemented `object_pairs_hook` scan — never grep.

## AD-6 re-extraction (2026-08-15) — post-coding-pass baseline

### Invocation

```bash
uv run python -m pytest tests -p conformance.record.plugin \
  --mp-record-vectors=conformance/vectors \
  --mp-record-date=2026-08-15 \
  --mp-record-commit=d5627564d7e5a6711c4980f72187563f27e4c7f7 \
  -o addopts="" -m "not live" -q
```

The stamped commit is the `ts-port/phase1-addendum` HEAD at extraction
time (after the AD-6 R2 emit fix and R9 smoke fix, before the generated
vectors commit). Record run: **7,116 passed, 1 skipped, 556 deselected,
0 failed** under the D1.4 freeze.

### Headline counts (manifest `counts`)

| Metric | PR-5 baseline | AD-6 actual | Delta |
|---|---|---|---|
| **Extracted vectors (manifest total)** | 2,530 | **3,007** | +477 |
| `builder` | 1,302 | 1,744 | +442 |
| `validation-error` | 64 | 65 | +1 |
| `wire` | 1,170 → 1,164* | 1,198 | +34 |
| `with_setup` | 116 | 118 | +2 |
| Bundles | 137 | 154 | +17 |

*The PR-5 ledger prose said 1,170; the committed manifest said 1,164 (the
stale-headline finding L1-F3). This table re-baselines from manifests only.

By capability: auth 39, bookmarks 412 (+148), cohorts 186 (+87),
data-governance 62 (+4), discovery 95, engage 233 (+34), entities 608 (+26),
filters 190 (+83), flows 62 (+11), funnels 141 (+24), pagination 39,
replays 94 (+60), retention 76, segmentation 67, streaming 23, validation 680.

### Authored vectors (unchanged by extraction; runner-countable)

| Family | Vectors |
|---|---|
| Seed authored (compat, wire-stub, uncovered codes, phase008 parse, rrweb, chunks, date-builders, live-query transforms) | 79 |
| AD-5 storybook parse harvest (E1) | 69 |
| **Authored total** | **148** |

(JSONL line counts additionally include 13 authored `$bundle` records; the
9 wirestub wire vectors run only under the TS runner's `VectorFetch` and
ARE part of the 79.)

### Corpus total vs the ≥3,000 target (R1 re-baseline)

**3,007 extracted + 148 authored = 3,155 — the 3,000 target is MET
(+155).** The PR-5 shortfall (2,536-era headline; true baseline
2,530 + 79 = 2,609, gap 391) is closed by exactly the two sanctioned
addendum tracks: the E2 coding pass recovered all 14 `uncoded_raise`
exclusions and added +477 extracted vectors (within the design's
plausible band once the §5 guard-entry registry extension is counted),
and the E1 storybook harvest added 69 authored parse vectors.
Per-site yield check (GATE-VERDICT R1 expectation ≥2 recordable
tests/site): 138 coded sites produced 442 net new builder-kind vectors —
≈3.2 per site.

### Exclusion table — AD-6 actual vs PR-5 actual

| Category | PR-5 | AD-6 | Note |
|---|---|---|---|
| `live` (deselected) | 556 | 556 | unchanged |
| `hypothesis` | 537 | 537 | runtime-detected, unchanged |
| `cli` | 506 | 506 | unchanged |
| `no_seam_hit` | 2,668 | **2,142** | −526: guard-entry registration (coding-pass §5 item 2) turned pure constructor-guard tests into seam-hitting recordings |
| `wire_call_no_transport` | 610 | **638** | +28: new B3 tests for workspace/api_client guards that raise BEFORE transport (`WS*`/`WR*`/`AC*` codes) — exactly the design §4-B3 caveat; those guard contracts ride Layer 3 |
| `uncoded_raise` | 14 | **0** | the E2 worklist fully recovered; residual is zero (key absent from the manifest) |
| `unserializable_input` | 25 | 25 | unchanged |
| `raw_transport_no_entrypoint` | 34 | 34 | unchanged |
| `layer3_deferred` | 1 | 1 | MAX_PAGES static patch only |
| `test_local_clock` | 1 | 1 | unchanged |
| `fs_dependent` | 4 | 4 | unchanged |
| `skipped_upstream` | 1 | 1 | contract placeholder |

### Vector-id churn vs the PR-5 corpus (honest diff)

509 ids added, 32 removed, 2,498 shared. Of the 32 removed:

- 8 are D3 ordinal reshuffles (`-N` suffix moves when a test emits more
  vectors than before); the logical vector persists under a new ordinal.
- 24 are nested-call suppressions: tests whose inline
  `CohortDefinition.to_dict` / `types._sanitize_raw_cohort` /
  `bookmark_builders.build_filter_entry` recordings previously fired at
  depth 0 now run INSIDE newly registered outer seams
  (`Filter.in_cohort`, `CohortDefinition.all_of`,
  `build_flow_property_filter`, `build_flow_cohort_filter`, …) and are
  suppressed by the plugin's re-entrancy guard. Each such test still
  emits its outer-seam vector (e.g. 9/16/32 new vectors for the three
  B2-registered bookmark_builders functions), and direct-call coverage
  of the inner seams persists from their dedicated tests.

Among the 2,498 shared ids, exactly **2** changed `call.session`: the two
pin-lifecycle vectors (see R2 below). No other shared vector changed
session content.

### Determinism proof (D3/D8)

The full extraction was run twice back-to-back with identical injected
stamps into two fresh directories; `diff -r` over the two trees:
**byte-identical** (`DIFF_EXIT=0`). Diff-tool sensitivity proven by a
perturbed-byte control (one digit flipped in a manifest copy →
`DIFF_EXIT=1`).

### Corpus runner

`python -m conformance.runner --vectors conformance/vectors --report json`
at the vectors commit: **3,155/3,155 passed, 0 failed** (runner-reported
`runtime_seconds` 2.2; wall time 2.6 s via `/usr/bin/time -p` including
corpus load). Replaying the new coded-guard vectors required two runner
extensions (committed with AD-6, before the vectors commit):
`error_only` target resolution (constructor targets call the class;
classmethod targets bind through the class) and VAR_POSITIONAL input
binding (`Filter.list_contains(*item_filters)` replays positionally).
The TS runner needs the mirrored mapping only when Phase 3 ports these
families (unported vectors are counted, not failed) — noted for AD-9.

## GATE-VERDICT R2/R3 dispositions (recorded per the addendum task)

- **R2 (pin-lifecycle precondition) — IMPLEMENTED.** `emit.py` now
  encodes `call.session` from the FIRST wire call of a vector (the
  pre-setup state) instead of the measured call's post-mutation session.
  The two `TestPinLifecycle` vectors regain `workspace_id: 777` in
  `call.session` with their pin-clearing `api_client.use` setup entries,
  making the pin-clear contract discriminating at Layer 1 (audit L3-F1).
  Corpus-wide impact audited: exactly those 2 vectors changed.
- **R3 (credential-redaction message assertions) — LAYER-3-ONLY, by
  explicit deferral.** No `message_not_contains` field is added to the
  operative schema or the runners. The redaction-in-error-message family
  (`tests/unit/_internal/test_replays_service.py::…::
  test_transport_error_redacts_signed_credential` and the sibling
  `redact` tests in that file; audit finding L3-F2) asserts message
  CONTENT, which D6 rule 6 / R5.4 deliberately make unrepresentable in
  vectors (`_encode_error` strips messages; the schema marks
  message/suggestion/fix "deliberately unrepresentable"). The recorder
  cannot detect message-content assertions to auto-emit such a field,
  and hand-authoring wire-error vectors for the CDN fetch path would buy
  ~1 vector at the cost of a schema + dual-runner change. DISPOSITION:
  these contracts are carried by the Layer-3 translated tests
  (`test_replays_service` ports with their `not in str(error)`
  assertions intact); Layer 1 locks the class+code contract
  (`MixpanelHeadlessError` / `CDN_FETCH_ERROR`) only. If Layer 1 must
  ever stand alone, revisit via a `message_not_contains` schema field in
  BOTH runners (TS side would land in AD-9 scope).

---

## Historical: PR-5 extraction ledger (2026-08-14 baseline, superseded)

The original PR-5 reconciliation against the D10 estimates is preserved
below unchanged except for this heading; its headline counts are
superseded by the AD-6 section above (and were already flagged stale by
GATE-VERDICT L1-F3: prose said 2,536/19 where the manifest said 2,530/25).

### Invocation (PR-5)

```bash
uv run python -m pytest tests -p conformance.record.plugin \
  --mp-record-vectors=conformance/vectors \
  --mp-record-date=2026-08-14 \
  --mp-record-commit=52696743b913a0c4c152deb48af987ae412b5aee \
  -o addopts="" -m "not live" -q
```

No `conformance/record/exclusions.args` file is needed: every D10 exclusion
besides `-m "not live"` is detected at runtime by the plugin (hypothesis via
`hasattr(item.obj, "hypothesis")`, CLI via `CliRunner.invoke` observation,
destructive via marker, the rest per-capture at emit time), so the corpus
denominator stays honest without brittle `-k` selectors.

### Headline counts (PR-5 manifest `counts`)

| Metric | Value |
|---|---|
| Total vectors | 2,536 (prose; manifest said **2,530**) |
| `builder` | 1,302 |
| `validation-error` | 64 |
| `wire` | 1,170 (prose; manifest said **1,164**) |
| `with_setup` | 116 |
| Bundles | 137 |
| Record run | 6,768 passed, 1 skipped, 556 deselected, 0 failed |

By capability: auth 39, bookmarks 264, cohorts 99, data-governance 58,
discovery 95, engage 199, entities 587, filters 107, flows 51, funnels 117,
pagination 39, replays 35, retention 76, segmentation 67, streaming 23,
validation 680.

### D10 exclusion table — estimate vs PR-5 actual

| Category | D10 estimate | Actual | Reconciliation |
|---|---|---|---|
| `live` | 556 | 556 deselected | `-m "not live"` deselects at collection, so live tests never reach per-item suppression; the count is pytest's deselected total (547 tests/live + 9 integration, matching recon). Not a manifest key by design of the mechanism. |
| `hypothesis` | 558 (556 `_pbt` + 2 structural) | **537** | Runtime detection is authoritative (D10: "NOT filename-only"). `-k "_pbt"` selects 556 tests, but 21 of them are plain example-based tests colocated in `_pbt` files without `@given` — those record normally (correct per D10). The 2 structural `@given` tests in `test_query_user_structural.py` ARE runtime-detected. 537 + 21 non-PBT-in-pbt-files + 2 already counted = the 558 file-level estimate reconciles. |
| `cli` | plugin-emitted | **506** | Per-test `CliRunner.invoke` observation, as designed. |
| `destructive` | plugin-emitted | **0** | No `destructive`-marked test exists in the non-live selection (the marker rides live suites). |
| `contract-marker` / `skipped_upstream` | 1 | **1** | The self-skipping contract placeholder (test_workspace_lazy_resolve.py:110). |
| `no_seam_hit` | est. several thousand | **2,668** | Pure unit tests of config/exceptions/formatting/resolver etc. |
| `raw_transport_no_entrypoint` | est. <20 | **34** | Above estimate but same shape: P7 raw-httpx patterns (`_iter_jsonl_lines` chunk tests, OAuthFlow.login PKCE traffic — login is deliberately not a registry entry, D2 exclusion 3). Callsites listed in `manifest.exclusion_details`. |
| `layer3_deferred` | est. 10-25 | **1** | Only the static MAX_PAGES-patch nodeid (D2 exclusion 2). DELIBERATE deviation for the duration-assert family: those tests (6 in `TestRetryAfterHardening`, the pagination Retry-After class) fire ordinary 429 request SEQUENCES whose vectors are fully replayable — D2 exclusion 1 defers only the sleep-DURATION math, and D10 itself mandates keeping the pagination Retry-After class ("excluding on that signal would strip the R6.1 paginator-retry invariant"). Excluding whole tests would have deleted exactly the sequence coverage smoke patches S12/S13 need, so their vectors are IN and only the duration contract is (implicitly) Layer-3. OAuth interactive login traffic lands in `raw_transport_no_entrypoint` instead (no registry entry to attribute to). |
| `test_local_clock` | est. ≤30, one file | **1** | Verified: exactly one test in the suite patches the module clock attribute (`test_bookmark_builders.py::TestBuildTimeSection::test_from_only_fills_today`). The ≤30 estimate was a file-level ceiling. PR-7 authors the RECORD_EPOCH replacement. |
| `fs_dependent` | est. <15 | **4** | Lookup-table `tmp_path` uploads; callsites in `exclusion_details`. |
| `unserializable_input` | expected ~0 | **19** (25 by final manifest) | Callsites in `manifest.exclusion_details`. Two sub-families: (a) `unittest.mock` objects passed as entry-point arguments (rejected by the codec — audit finding F2; e.g. the rotating-`TokenResolver` freshness tests and `MagicMock(spec=CohortDefinition)`); (b) per-request-varying resolver bearers (D5.2 refinement). Each is a mock-behavior contract a vector cannot carry; Layer-3 translated tests own them. |
| `uncoded_raise` | ceiling ~38 VE + 7 TE + 124 pydantic sites | **14** | R5.5 exclusions with the worklist in `exclusion_details.uncoded_raise`. Far below ceiling because most uncoded-raise TESTS never touch a registry entry point (they unit-test types directly → `no_seam_hit`). **Recovered to 0 by the E2 coding pass — see the AD-6 section.** |
| `skipped/deselected` | plugin-emitted | 1 skipped upstream | See `contract-marker` row. |
| `freeze_incompatible` (risk register #2) | — | **0** | The full record run is green under the freeze; no test was excluded for failing under it. |

New categories not in the D10 table (all plugin-emitted, counted for
denominator honesty):

| Category | Actual | Meaning |
|---|---|---|
| `wire_call_no_transport` | 610 | Wire entry points ran but no transport fired (input-validation raises before any request, mocked-out internals). No wire contract to record. |
| `wire_state_only_traffic` | 0 in final manifest (folded) | Traffic attributed only to `wire_state` calls — cannot be a measured call (D2). |
| `partial_iterator` | (see manifest) | Streaming call whose iterator the test did not exhaust — unreplayable half-consumed contract. |
| `post_measured_traffic` | (see manifest) | Entry-point traffic after the measured (last `wire_api`) call — the D2 model cannot represent it. |

Denominator check: 6,769 collected non-live − 1 skipped = 6,768 ran;
exclusion counts are per-capture/per-call (a test can contribute both a
builder vector and an exclusion), so categories intentionally do not sum to
the test count.

### Builder/wire classification vs D10 net estimates (PR-5)

| D10 line | Estimate | Actual | Note |
|---|---|---|---|
| Builder-classified net | ~1,500 | 1,302 builder + 64 validation-error = **1,366** | The estimate double-counted tests that fire a builder through a facade AND assert only via the wire (those emit once), and ~130 uncoded-raise/enum/no-seam builder-file tests fell out of the denominator as designed. |
| Wire-classified net | ~1,330–1,360 | **1,170** | The gap is exactly the (unbudgeted-downward) `wire_call_no_transport` 610 bucket: recon counted per-FILE wire membership; per-test seam-firing classification (D1.3) is stricter. |
| Inflators (dual-seam, `-N` ordinals) | unbudgeted | present (116 `with_setup`, `-N` ids in bundles) | Positive but small, as predicted. |
| Extraction-supported floor | ~2,850 | **2,536** | Superseded: see the AD-6 target section. |

### The ≥3,000 target — PR-5 statement (superseded)

The PR-5 run reported 2,536 extracted, a shortfall of 464, "the honest
maximum the suite supports under the D10 rules" at that commit. The E2/E1
addendum changed the suite (coded guard sites + new tests + storybook
harvest); the AD-6 section above is the operative target statement:
**3,155 total, target met.**

### Determinism proof (PR-5)

The full extraction was run twice back-to-back with identical injected
stamps and `diff -r` (excluding the pre-existing `.gitkeep`) over the two
output trees: **byte-identical** (`DIFF_EXIT=0`). Earlier double-runs
caught and fixed a real nondeterminism (jittered virtual-sleep ticks
accumulating across tests — see EXTRACTION-AUDIT.md finding list).

### Extractor changes made during PR-5 (all fixed before the final run)

See `conformance/record/EXTRACTION-AUDIT.md` for the full finding list
(F1–F4 plus the pre-audit fixes B1–B5); every fix landed as code +
regression test in the PR-5 fix commit, and the corpus was re-extracted —
vectors were never hand-edited.

### P2-5a codec amendment — integral floats inside rich payloads (Risk #3)

Flipping the 159 `types.*` filter/metric/group vectors live in the TS
runner exposed a recorder-representability artifact: 13 INTEGRAL-valued
float leaves inside rich `$type` payloads (`Filter._value` `1e15`,
`SignedReplay.signed_at` `1716810000.0` ×8, `CreateFeatureFlagParams`
variant splits `1.0`/`0.0` ×4 across 2 vectors). A raw `1716810000.0`
token cannot survive the TS double-only decode (it collapses to the
integer and the C8(a) round-trip sweep diffs — phase2-design Risk #4
makes that drift deliberately visible). Per the Risk #3 workflow the fix
is recorder-side, never a hand-edit:

- `_encode_common` now emits integral floats **inside tagged
  dataclass/model payloads (input position only)** as
  `{"$type": "float", "value": repr(value)}`.
- the decode-side `float` arm accepts the canonical integral spellings
  (`repr(parsed) == spelling and parsed.is_integer()`) in addition to
  `Infinity`/`-Infinity`/`NaN`; non-integral finite floats stay raw JSON
  number tokens (D6 rule 3 unchanged for them) and bare-kwarg floats are
  untouched (the `compat.python_str` raw-token contract depends on
  them).
- the TS twin (`conformance-runner/src/codecs.ts`) gains the matching
  decode arm + `PyFloat` wrapper and the tag leaves the sweep's
  DECODE_GAP (the sweep header had assigned this closure to the P2-5a
  flip).

Corpus re-extracted and re-pinned after this change; the vector diff is
exactly the 13 float positions (verified before the re-pin commit).
