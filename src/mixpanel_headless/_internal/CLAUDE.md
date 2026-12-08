# Internal Implementation

Private infrastructure powering `mixpanel_headless`'s programmable interface to Mixpanel analytics. Do not import directly — use the public API from `mixpanel_headless` (`Workspace`, `mp.accounts`, `mp.targets`, `mp.session`, `Account`, `Session`, etc.).

## Files

| File | Purpose |
|------|---------|
| `config.py` | `ConfigManager` for `~/.mp/config.toml` — single schema (`[accounts.NAME]` / `[active]` / `[targets.NAME]` / `[settings]`); unknown keys are rejected with a clear error |
| `api_client.py` | `MixpanelAPIClient` — HTTP client; takes a `Session`; preserves the underlying `httpx.Client` across in-session axis switches; stamps the `User-Agent` from `client_metadata.py` on every request, and `query_origin` on Query API requests only (App API endpoints can refuse an unknown parameter) |
| `client_metadata.py` | `QUERY_ORIGIN` constant + `get_user_agent()` / `set_entry_point()` helpers — single source of truth for outbound client identification |
| `me.py` | `MeService` + per-account `MeCache` (`~/.mp/accounts/{name}/me.json`) |
| `pagination.py` | Cursor-based App API pagination |
| `redaction.py` | `safe_transport_error` — every site that copies an `httpx` error into a `MixpanelHeadlessError` message or `details` calls it and chains only the cause it returns. An `httpx.LocalProtocolError` (which `h11` words as `Illegal header value b'Bearer <token>\n'`) gets a fixed text; in other errors the values of the request headers are masked |
| `report_links.py` | Pure, stdlib-only report-link grammar: `parse_report_link` (total parser for report URLs, bare slugs, shortlinks, boards, legacy hashes), `build_slug_url` / `build_bookmark_url`, `generate_slug`; the `SLUG_APP_FOR_TYPE` table is the one line to change if the Insights app stops switching type from a funnels / retention slug |
| `io_utils.py` | `atomic_write_bytes` — `O_EXCL` + `os.replace` writes with explicit mode bits |
| `auth/` | The auth subsystem — see [`../auth_types.py`](../auth_types.py) for the public re-export and [`../../../context/auth-architecture-redesign.md`](../../../context/auth-architecture-redesign.md) for the design |
| `auth/account.py` | `Account` discriminated union (`ServiceAccount` / `OAuthBrowserAccount` / `OAuthTokenAccount`) + `TokenResolver` protocol |
| `auth/session.py` | `Session`, `Project`, `WorkspaceRef`, `ActiveSession` |
| `auth/resolver.py` | `resolve_session(...)` — single resolver with three independent axes (env → param → target → config) |
| `auth/token_resolver.py` | `OnDiskTokenResolver` — refreshes browser tokens, reads inline / env-var bearers |
| `auth/flow.py` | OAuth PKCE flow (browser tokens) |
| `auth/pkce.py` | PKCE challenge generation (RFC 7636) |
| `auth/callback_server.py` | Local HTTP callback server for the OAuth redirect |
| `auth/client_registration.py` | Dynamic Client Registration (RFC 7591) |
| `auth/storage.py` | `account_dir` / `ensure_account_dir` (per-account `~/.mp/accounts/{name}/` at `0o700`; files at `0o600`) |
| `auth/token.py` | `OAuthTokens`, `OAuthClientInfo` |
| `auth/credential_text.py` | `normalize_credential` — strips a secret or token where it enters (env, `config.toml`, `tokens.json`, stdin) and rejects a value that still holds a control character (for a bearer token: any whitespace or non-ASCII character) with a message that omits the value |
| `query/` | Query engine builders and validators (`user_builders.py`, `user_validators.py`) |
| `services/` | Domain services: `DiscoveryService` (events, properties, funnels, cohorts, bookmarks, lexicon), `LiveQueryService` (segmentation, retention) |
| `help/` | Built-in API reference behind `mixpanel_headless.reference` and `mp help`; offline — no network, no config read, never constructs a `Workspace` |
| `help/models.py` | Frozen `slots=True` result dataclasses with `to_dict()`: `HelpEntry`, `SearchResult`, `SearchHit`, `DocSections`, `SignatureDoc`, `ParamDoc`, `FieldDoc`, `MemberDoc`, `Group`, `UsageDoc`, `Hint` (all re-exported from the package root); three kind families `ExportKind` (what `classify()` returns) ⊂ `MemberKind` (+ `method`, `property`; the type of `SearchHit.category`) ⊂ `HelpKind` (+ `overview`, `listing`, `parameter`), plus `ParamKind` and `HelpFormat`; the `HelpEntry` docstring hosts the per-kind field packing table; `MemberDoc.__post_init__` rejects an unknown kind or a kind / signature mismatch |
| `help/docstrings.py` | Google-style docstring parser (`parse_docstring` → `DocSections`) |
| `help/inventory.py` | Public-surface inventory from the deduplicated `__all__` + `Workspace` members + namespace `__all__`s; classifies each name to one `ExportKind` |
| `help/registry.py` | `WORKSPACE_DOMAINS` (ordered domains, every public `Workspace` method in exactly one), `REFERENCE_HINTS` (every trigger names something public; every domain yields at least one hint), `WORKSPACE_HINT`, `DOCS_BASE`, `hint_url()`, `domain_of()`; a completeness test fails on any unregistered method |
| `help/resolve.py` | Query-string and object resolution to inventory targets (exact → unique case-insensitive → `HelpLookupError` with suggestions); a rejected `domain=` raises `HelpDomainError` |
| `help/introspect.py` | Signature, field, model-config, and class-section extraction; source annotations kept for display, resolved hints (per name, so one bad annotation drops one entry) used for cross-references and allowed values; `ParamDoc.kind` records the `inspect` parameter kind |
| `help/relations.py` | `used_by`, `referenced_types`, `see_also` (domain-based), exception subclass tree |
| `help/search.py` | Case-insensitive substring search over names, docstring summaries, enum members, and Literal values; hits sort by tier (`name`, then `doc`, then `member`), then category, then name; duplicates removed |
| `help/hints.py` | Hosted-docs hint selection (first matching trigger set wins; none for `types` / `exceptions`) |
| `help/render.py` | Pure renderers (`text`, `markdown`, `json`) — no Rich markup, no I/O; reads the fields the `HelpEntry` docstring assigns to each kind, prints `*` / `/` signature markers, and indents exception-tree rows from `MemberDoc.depth` |

## Auth Resolution

A single function — `auth/resolver.py::resolve_session(...)` — returns a `Session` by walking three independent axes:

| Axis | Priority order |
|------|----------------|
| Account | env (`MP_USERNAME`+`MP_SECRET`+`MP_REGION` for SA; `MP_OAUTH_TOKEN`+`MP_REGION` for static bearer) → explicit param → target → `[active].account` |
| Project | env (`MP_PROJECT_ID`) → explicit param → target → `account.default_project` |
| Workspace | env (`MP_WORKSPACE_ID`) → explicit param → target → `[active].workspace` (may resolve to `None` and lazy-resolve later) |

Service-account env vars win over `MP_OAUTH_TOKEN` when both sets are complete (preserves PR #125 behavior). The resolver is pure-functional: no network I/O, no `os.environ` mutation, deterministic on repeat invocations with identical inputs.

When the workspace axis resolves to `None`, the workspace is auto-discovered lazily on the first workspace-scoped call (`MixpanelAPIClient.resolve_workspace_id`). Discovery order: the cached `/me` response (via a `WorkspaceResolver` the `Workspace` facade injects with `set_workspace_resolver`) → `GET /projects/{pid}/workspaces/public` → `GET /projects/metadata/index` (service-account fallback). All three sources share one selection rule (`me.select_workspace_id`): global view, then "All Project Data", then default, then first visible, then first. Reusing the per-account `/me` cache avoids a redundant, uncached `/workspaces/public` round-trip; `data-definitions`/Lexicon calls already degrade to project-scoped paths when no workspace is set, so they never force discovery. Error handling across the chain is deliberate: a 403/404 from a source means "this credential can't use it" and falls through to the next, but auth (401), rate-limit (429), server (5xx), and network errors propagate rather than being masked as a missing workspace. Only when every source is exhausted without an answer does it raise `WorkspaceScopeError`.

## Error Handling

`MixpanelAPIClient` maps HTTP errors to exceptions:
- 401 → `AuthenticationError`
- 429 → `RateLimitError`
- 400 → `QueryError`
- 5xx → `ServerError`

All exceptions include request/response context for debugging.

## Testing

Components accept dependencies via constructor injection:

```python
config = ConfigManager(_config_path=tmp_path)
session = resolve_session(config=config)
client = MixpanelAPIClient(session=session, http_client=mock_http)
```

For the auth subsystem specifically:
- `tests/unit/test_resolver.py` and `tests/pbt/test_resolver_pbt.py` lock the per-axis priority order
- `tests/integration/test_cross_project_iteration.py` and `test_cross_account_iteration.py` lock `httpx.Client` preservation across `Workspace.use(...)` swaps
- `tests/unit/test_loc_budget.py` is the LoC regression guard for the auth surface
