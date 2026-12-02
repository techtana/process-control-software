# Installation manual

This manual installs the suite's Python packages on one machine:
`mfg_contracts` (shared records), `mfg_sim` (simulated line), `mfg_change`
(change management), `mfg_recipe` (recipe management) and `r2r_control`
(process control). They are libraries, with no service to run and
no devices to set up.

## What you need

- Python 3.10 or newer. It was last checked on 2026-12-01 with Python 3.14,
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

4. **Install the packages.** Run this in the repository root. The `[test]`
   extra adds pytest and matplotlib.

   ```bash
   pip install -e contracts -e sim -e modules/change -e modules/recipe -e "modules/control[test]"
   ```

   You should see `Successfully installed` with `mfg-change-0.1.0`,
   `mfg-contracts-0.1.0`, `mfg-recipe-0.1.0`, `mfg-sim-0.1.0` and
   `r2r-control-0.3.0`. Each package also installs on its
   own: for `r2r_control` alone, `pip install -e modules/control` is enough.
   Add `[viz]` if you want the diagnostic figures without the test tools.

5. **Check the install.** Run the test suite from the repository root.

   ```bash
   pytest
   ```

   You should see `169 passed`, after about 40 seconds. To test one project
   only, run `pytest` inside its folder (`modules/control` gives `92 passed`). If any test fails, see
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
pip install -e contracts -e sim -e modules/change -e modules/recipe -e "modules/control[test]"
```

If you installed `r2r_control` before 2026-12-01, this step is required: the
package moved from `src/` to `modules/control/src/`, and the old install
points at a folder that no longer exists.

Then run `pytest` again. Read `CHANGELOG.md` for any behaviour changes.

## Removing

Delete the `.venv` folder, and the repository folder if you no longer need it.
Nothing is installed outside them.
