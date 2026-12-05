# Installation manual

This manual installs the suite's Python packages on one machine: the shared
records (`mfg_contracts`), the simulated line (`mfg_sim`), every module under
`modules/`, and the site runtime (`mfg_runtime`). They are libraries, with no
service to run and no devices to set up.

## What you need

- Python 3.11 or newer (3.10 is enough without the site service). It was last checked on 2026-12-01 with Python 3.14,
  numpy 2.5, pandas 3.0 and scipy 1.18. (`r2r_control` alone still supports
  Python 3.9.)
- Git, to clone the repository.
- About 300 MB of disk space for the Python environment.
- An internet connection, the first time, to download the dependencies.

## Steps

1. **Get the code.** Clone the repository and open its folder.

   ```bash
   git clone https://github.com/<owner>/process-control-software.git
   ```

   ```bash
   cd process-control-software
   ```

2. **Create a virtual environment.** It keeps the toolkit's packages apart from
   the rest of your system.

   ```bash
   python -m venv .venv
   ```

3. **Activate it.** On Windows (PowerShell):

   ```bash
   .venv\Scripts\activate
   ```

   On Linux or macOS:

   ```bash
   source .venv/bin/activate
   ```

   Your prompt should now start with `(.venv)`.

4. **Install the packages.** Run this in the repository root. The file lists
   every project, in editable mode, with the test tools.

   ```bash
   pip install -r requirements-dev.txt
   ```

   You should see `Successfully installed` with seventeen packages, among them
   `mfg-contracts-0.5.0`, `mfg-service-0.1.0`, `mfg-runtime-0.1.0` and `r2r-control-0.3.0`. Each
   package also installs on its own, with only what it needs: for example
   `pip install -e contracts -e modules/spc`. For `r2r_control` alone,
   `pip install -e modules/control` is enough; add `[online]` for the online
   controller and `[viz]` for the diagnostic figures.

5. **Check the install.** Run the test suite from the repository root.

   ```bash
   pytest
   ```

   You should see `338 passed`, after about a minute. To test one project
   only, run `pytest` inside its folder (`modules/control` gives `104 passed`). If any test fails, see
   [Troubleshooting](troubleshooting.md).

6. **Run the walkthrough.**

   ```bash
   python modules/control/examples/walkthrough.py
   ```

   It prints one section per component and ends with `Done.`

## On Windows

Reports contain characters such as `≈`. If you send the output to a file or a
pipe, start Python in UTF-8 mode:

```bash
python -X utf8 modules/control/examples/walkthrough.py
```

Or set the environment variable `PYTHONUTF8=1` once for the session.

## Updating

Pull the new code with the virtual environment active, then reinstall.

```bash
git pull
```

```bash
pip install -r requirements-dev.txt
```

If you installed `r2r_control` before 2026-12-01, this step is required: the
package moved from `src/` to `modules/control/src/`, and the old install
points at a folder that no longer exists.

Then run `pytest` again. Read `CHANGELOG.md` for any behaviour changes.

## Removing

Delete the `.venv` folder, and the repository folder if you no longer need it.
Nothing is installed outside them.
