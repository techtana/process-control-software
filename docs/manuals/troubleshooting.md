# Troubleshooting

Start with the symptom you see, then work through the cause and the fix.

## Health check

Run these with the virtual environment active. Each line should succeed.

```bash
python -c "import mfg_runtime, r2r_control; print(mfg_runtime.__version__, r2r_control.__version__)"
```

```bash
pytest
```

The first prints `0.1.0 0.3.0`. The second, in the repository root, ends with
`344 passed`.

## Problems

| What you see | Likely cause | Fix |
|---|---|---|
| `UnicodeEncodeError: 'charmap' codec can't encode character` | Windows, with output sent to a file or pipe | Run `python -X utf8 ...`, or set `PYTHONUTF8=1`. |
| `UnicodeDecodeError` in `test_architecture.py` | An older checkout that reads sources with the Windows code page | Update to this branch, or run `python -X utf8 -m pytest`. |
| `cannot import name '_imaging' from 'PIL'` in a figure test | A broken Pillow install | `python -m pip install --ignore-installed pillow` |
| `ModuleNotFoundError: No module named 'r2r_control'` | Package not installed, or the virtual environment is not active | Activate `.venv`, then in the repository root run `pip install -r requirements-dev.txt`. This also happens after updating from a checkout older than 2026-12-01, because the package moved to `modules/control/`. |
| `ModuleNotFoundError: No module named 'mfg_...'` | That project is not installed | `pip install -r requirements-dev.txt` in the repository root, or install just that project with `pip install -e <folder>`. |
| `RecipeError: ... must be approved and not yet applied` or `SiteError: ... must be approved` | The change request is still proposed, was rejected, or was already used | Approve it in the change log, or raise a new one. Each change request is used once. |
| `RecipeError: change ... is for recipe 'X@2', not recipe 'X@1'` | The change request names a different target | Raise a change whose `target_id` names exactly what you are doing (see the change-management playbook). |
| `RecipeError: ... exceeds the approved limits` | An adjustment moves a setpoint further than its adjustment limits | Expected protection. Widen the limits through a change, or release a new recipe version. |
| `ToolOnHold` from `process_next` | A critical SPC or anomaly alarm held the tool | Follow the alarm-response playbook; a person releases the hold with a note. |
| `AccessError: '<user>' lacks '<permission>'` | The account's roles do not allow that action | Ask an administrator for the role through a `user_access` change, or ask someone who holds it. The refusal is recorded. |
| `AccessError: ... has no account` or `... is deactivated` | The user ID is unknown or switched off (system names such as `fdc` never have accounts) | Use a person's active account. |
| `SiteError: a change to an account cannot be decided by its own user` | You tried to approve a change to your own account | Another administrator must decide it. |
| `SiteError: ... holds JSON-lines logs ...; migrate them first` | A site created before 2026-12-03 | Stop the service and run `mfg-service migrate-storage --config site.toml`. |
| `ContractError: Run cannot be looked up by 'chamber'` | Code asked a store for a field that is not indexed | Use an index field (`INDEX` in `mfg_contracts.store`), or filter the results yourself. |
| `SiteLocked: ... is already open in another process` | Another service, container or script has the site folder open | Stop the other one. Only one process may use a site folder. |
| Service will not start: `MFG_SESSION_SECRET must be set` | The secret is missing or shorter than 32 characters | Set it in `.env`, or point `MFG_SESSION_SECRET_FILE` at a file. |
| Service will not start: `auth.mode = 'dev' is only allowed with server.host on 127.0.0.1` | Developer sign-in on a reachable address | Use OIDC, or bind to 127.0.0.1. |
| "Sign-in unavailable: the sign-in provider could not be reached" | The server cannot reach `auth.issuer` | Check the URL and the server's outbound network and proxy. |
| "Sign-in failed: the token was rejected (invalid_claim)" | Issuer, client ID or clock mismatch | Check `auth.issuer` and `auth.client_id` against the provider, and the server clock. |
| "No access: you signed in as X, but that user has no account" | The claim value has no suite account | Add the account (a `user_access` change), or set `auth.user_claim` to the claim your account IDs use. |
| API returns 403 `csrf` | A browser-session request without the `X-CSRF-Token` header | Send the token from `GET /api/v1/me`, or use a bearer token. |
| `/healthz` returns 503 | The loop stopped or has not collected for several ticks | Check the service log; `GET /api/v1/status` shows the last error. |
| `AccessError: bootstrap needs at least two administrators` | A new site was started with one administrator | Bootstrap with two or more. |
| Anomaly alarms saying a run "was not judged" | Setpoints moved outside the anomaly model's baseline | Collect a new baseline and refit the model (`fdc_model` change). |
| `Site.status()` shows held records | Collection received measurements or runs whose lot or run has not arrived | Check the equipment adapter delivers lots and runs; held records are accepted when they arrive. |
| `ContractError: ... line N is not a valid record` on start | A site log file is damaged at that line | Restore the file from backup. Do not delete lines by hand: the logs are the audit trail. |
| `EventTable frame missing columns: [...]` | A column name in `EventTable(...)` is not in the table | Check the spelling against `df.columns`. |
| `recommended and used knob columns must align one-to-one` | The two knob lists have different lengths | List the same knobs, in the same order, in both. |
| `... has shape (a, b), expected (n_out, n_knob)` | A gain matrix with the wrong orientation | M must be outputs × knobs. |
| Provenance note "N inline rows left out: missing knob or feedforward values" | Empty cells in knob or feedforward columns | Expected: those rows are not used for the gain. If many rows are left out, fill the gaps at the source. |
| `ValueError: no measured data usable for gain identification` | No measured outputs, or every inline run is closed-loop and there is no DOE | Check the output columns, and supply a DOE or open-loop runs. |
| `fb.gain_source` is `closed-loop inline (endogenous fallback)` | No usable DOE | Treat the gain as unreliable. Run a DOE. |
| `ValueError` from `.index` in `RegressionMachine.fit` | The output name is not in `y_cols` | Pass one of the names in `y_cols`. |
| `AttributeError: unknown RunConfig field` | A misspelled setting in `default_run_config(...)` | Check the field names in `modules/control/src/r2r_control/config/schema.py`. |
| `RunConfig.targets/lsl/usl are required to simulate` | Simulation requested without spec limits | Set `targets`, `lsl` and `usl` for every output. |
| Pipeline log has no "gate 3/5" line | `targets` was not set, so simulation was skipped | Set `targets`, `lsl` and `usl`. |
| Diagnosis says "unidentifiable from available data — excitation required" | Knobs barely move under tight control | This is a correct answer. Use the planner to design excitation. |
| "gain mismatch" or "QR attribution: deferred" on a loop you trust | The gain check is biased under feedback (known issue) | Confirm with the model-consistency check (supply `y_pred`) or a DOE. |
| No feedforward candidates where you expect one | Weak effect, a conservative significance test, or the gold holdout lowering selection power | Try `RegressionMachine(gold_holdout=False)`, or collect more runs. |
| Cpk shows `insufficient samples` | Fewer measured runs than `min_samples` (8) | Collect more measured runs. |
| The tests take a minute or more | The constrained MPC is slow | This is expected on slow machines. |
