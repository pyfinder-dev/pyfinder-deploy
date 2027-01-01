# Prepare ShakeMap data

**First installation.** If you already have one or both global grids,
[supply their paths](#use-files-you-already-have) when you run
[`make install`](../README.md). Otherwise the installer offers to download
the missing files. It shows the planned action per grid before approval.

**Existing installation.** [Inspect](#inspect-existing-grids) or
[validate](#validate-the-grids) the grids before deciding whether to
[replace a file](#replace-an-existing-grid).

Run commands from `pyfinder-deploy`. Before using `make data` for the first
time, [prepare the folders and settings](../README.md#prepare-the-folders-and-settings).

| What you need | Who supplies it | When |
| --- | --- | --- |
| Two global grids, even for a regional installation | [Import your copies](#use-files-you-already-have) or [download missing grids](#download-missing-grids) | Before finalizing ShakeMap |
| Mapping support, STREC and Slab2 data | The image build | Automatic |
| California verification package | [Reuse, import or download](#installation-test-data) | Required during finalization, even for a global installation |
| Built-in FinDer and ShakeMap coverage boundaries | PyFinder includes these in its image | Automatic |
| Five configuration files for each bundled ShakeMap region | Finalization copies missing profile folders | Automatic |
| Extra ShakeMap grids, model selection polygons and models | [Check what ShakeMap already has](#check-what-shakemap-already-has) | Only for regional calculations |

## Global grids

The VS30 grid describes ground conditions. The topography grid supplies elevations
for maps. The global installation test needs both, even if you plan to run only
regional calculations.

| File | Approximate size | Destination on the host |
| --- | --- | --- |
| [`global_vs30.grd`](https://apps.usgs.gov/shakemap_geodata/vs30/global_vs30.grd) | 610 MB | `runtime/shakemap/data/global/vs30/global_vs30.grd` |
| [`topo_30sec.grd`](https://apps.usgs.gov/shakemap_geodata/topo/topo_30sec.grd) | 250 MB | `runtime/shakemap/data/global/topo/topo_30sec.grd` |

Download each file using the links above or use your existing copies.
Create the folders if needed and put each file in the location shown.
Use regular files and folders without symbolic links.
A valid file here takes priority over a source path. If the
grid is missing, the helper copies the source you supply. A failed import
stops setup without downloading a substitute. Allow 860 MB of free space
to copy both files. The originals stay in place.

The helper checks file format, size and SHA-256 against the project's
approved USGS copies. A different grid with the same name will fail.
If a file fails validation, [check which copy needs attention](#recover-from-an-invalid-grid).
Finalization checks the mounted grids again inside Docker.

### Download missing grids

To have ShakeMap check existing files and download missing ones from USGS,
run the command below. Skip this step when using `make install`.

```sh
make data
```

Look for `[OK] Both global grids passed validation.` Once both images
are ready, [test and start ShakeMap](../README.md#stage-3-test-and-start-shakemap).

### Use files you already have

Choose one command and replace the example paths. With both paths supplied,
the installer skips both grid downloads. Use single quotes if a path contains
a dollar sign, for example `VS30_SOURCE='/data/$archive/global_vs30.grd'`.
Repeat the same options on retry.

**For guided installation**, run this in place of plain `make install`.
It includes the grid import.

```sh
make install \
  VS30_SOURCE="/path/to/global_vs30.grd" \
  TOPO_SOURCE="/path/to/topo_30sec.grd"
```

#### Import only the grids

Use this command for [Stage 2](../README.md#stage-2-prepare-the-shakemap-data) to copy your files.
Skip it when using `make install`.

```sh
make data \
  VS30_SOURCE="/path/to/global_vs30.grd" \
  TOPO_SOURCE="/path/to/topo_30sec.grd"
```

For either command, you can supply just one path. The helper reuses the other
grid if valid and downloads it if missing. To check files in place without
downloading or copying anything, [validate the grids](#validate-the-grids).

Even with both grids available locally, builds and the separate
[California verification package](#installation-test-data) can still need internet
access. `NO_CACHE=1` controls Docker build layers and has no effect on grids.

When `make install` reuses a ready ShakeMap service, it skips grid preparation.
For a deliberate change, [stage a replacement](#replace-an-existing-grid).

If the second grid fails or you press Ctrl+C while preparing it, the helper
reports the action and path for the first grid. A retry reuses a valid
installed grid. A staged replacement stays pending.

### Inspect existing grids

**Optional.** If you're unsure what's already installed, this read-only
command shows the paths, whether each grid exists and whether it's readable.
Look for `"staged": true` to find replacements awaiting finalization.
Inspection skips the full checksum check.

```sh
make data DATA_ACTION=inspect
```

### Validate the grids

Use this read-only check for manually copied files, troubleshooting or checking
an existing installation before finalizing it again. It reads both files in
full. Skip it after a successful download or import with the helpers above.

```sh
make data DATA_ACTION=validate
```

- **Exit status 0** means both grids match.
- **On failure**, check the reported path and read permissions first.
  If the file itself is invalid, [follow the recovery steps](#recover-from-an-invalid-grid).

For the full JSON report, redirect standard output from the command above.
The report includes `pinned_integrity_valid` and a `corrective_action` for
each failed grid.

### Recover from an invalid grid

If the **source file** failed to import, correct its path or supply a valid copy
and repeat the command. The helper never downloads a substitute for a failed import.

If the **destination file** in [the table above](#global-grids) is corrupt,
supplying a different source path alone cannot fix it. The installer checks
the existing file first and leaves it in place.

- **First installation, no service using these files.** After the command exits,
  move only the confirmed bad file to a safe location outside `runtime/`.
  Repeat `make install` or `make data` with your local paths.
  The helper reuses valid grids and fills each missing one from its source
  or by download. Staging alone cannot fix this retry because the installer
  checks both grids before finalization.
- **Existing service.** Leave the active files in place and
  [stage the replacement](#replace-an-existing-grid).

### Installation test data

**Finalization requires a separate California verification package** (about
12 MB for ShakeMap 4.5.0). It contains test settings and local California data.
The global test itself uses the South Napa event files in the image and the
two global grids. It uses no files from this package.

Finalization reuses a valid package or downloads a missing one, even if you
supplied both global grids. **A package error stops finalization.** On an
existing installation, ShakeMap has already stopped and any pending grids
have been activated by then. To avoid a download during maintenance, prepare
the package before stopping the service. On a new installation you can do
this before `make install`.

From `pyfinder-deploy`, [activate the workspace environment](installation-and-operations.md#host-prerequisites).
If the host tools are not installed yet, run `python -m pip install -e ../shakemap-docker`.
In the same terminal, set these variables. Use the image version without
the leading `v` and the matching ShakeMap checkout.

```sh
test_tool=../shakemap-docker/scripts/prepare-shakemap-verification-data.py
test_dir=runtime/shakemap/data/test/4.5.0
```

- **Check an existing package** with `python "$test_tool" validate --destination "$test_dir"`.
- **Download a missing package** with `python "$test_tool" prepare --destination "$test_dir"`.
- **Import local source files** by listing the expected paths first.

```sh
python "$test_tool" list-sources
```

Arrange the files under a folder of your choice using each listed `manual_path`.
Replace `/path/to/test-sources` with that folder.

```sh
python "$test_tool" prepare --source-dir "/path/to/test-sources" \
  --destination "$test_dir"
```

Keep `--destination` even if an older package README omits it. Otherwise the
helper uses `runtime/shakemap/data/test/v4.5.0` in the ShakeMap checkout
instead of this deployment's `test/4.5.0`. If validation fails, check the
path and permissions first. The helper leaves invalid packages in place.
With the service stopped, preserve a confirmed bad package outside `runtime/`
and repeat preparation. After success, resume [installation](../README.md)
or planned maintenance.

## Regional file checklist

**Skip this section for the initial global installation.** The supplied files
are non-operational examples. Supply compatible native files, grids and
models for the profiles you choose. Use your own profile names and coverage.
PyFinder includes
the boundaries it uses to select profiles. The polygons below serve a separate
purpose inside ShakeMap, where they select scientific models. A matching
filename alone does not mean the files are interchangeable.

### Check what ShakeMap already has

Start with the profile's result in `make check`, even before startup.
If you see only a count, use `./scripts/check-deployment.sh --json` for names. Reuse the result
if the service image, settings and files are unchanged. If your profile
wasn't checked or you need individual file details, run this command with
ShakeMap running. Replace `italy` and the host port with your own values.

```sh
shake-in-docker --url http://127.0.0.1:9010 check --configuration italy
```

- **If the profile passes its static check** in `make check` or returns
  `NO_KNOWN_BLOCKERS` in the direct check, keep the existing files and
  [test a representative event](verification.md#run-one-representative-calculation).
- **Missing or unreadable files** — check the reported path and [permissions](installation-and-operations.md#fix-permission-errors)
  first. In the direct report's `findings`, look for `key` set to `layer_dir`
  and read each polygon's `resolved_path` and `status`. ShakeMap can supply
  layers from the image. An `OK` confirms readability alone.
- **Missing models** — [check the model settings](#check-models-and-run-a-regional-test)
  and review unresolved questions with the profile owner.
- **`UNVERIFIED` or `INCOMPLETE`** — read the reason. Check service access
  if no report was available. Resolve unknown model or data requirements
  before relying on the profile.

Obtain only missing files and model code. The global download helper supplies
no additional regional data. Use approved versions from the profile owner,
record their sources and checksums and keep your original copies.

### Choose the files

For reference, see the bundled profiles in `../shakemap-docker/regional-configs/`.
For example, `italy/modules.conf` lists the model classes and modules for Italy.
Apply changes to the copies in the deployment directory.

| Profile | What to put in `runtime/shakemap/data/regional/<profile>/` |
| --- | --- |
| Bundled | Leave the folder absent until finalization copies it from the image. Even an empty existing folder prevents this copy. |
| Custom | Copy `gmpe_sets.conf`, `model.conf`, `modules.conf`, `products.conf` and `select.conf` from your approved configuration or adapt a complete example. |
| Already installed | Back up the existing files before editing. Supply any missing files yourself. Finalization skips existing folders. |

For example, a custom profile named `my_shakemap` has this layout.

```text
runtime/shakemap/data/regional/my_shakemap/
├── gmpe_sets.conf
├── model.conf
├── modules.conf
├── products.conf
└── select.conf
```

The table describes the examples only. They illustrate keeping the named
grid and `topo_30sec.grd` beside each profile's configuration files. Finalization
does not supply those local grids. Reference an existing approved file directly
to avoid storing a second copy.

**Common polygons** are `california.wkt`, `taiwan.wkt`, `japan.wkt`, `china.wkt`,
`new_zealand.wkt`, `chile.wkt` and `europe_share.wkt`.

| Profile | VS30 grid named in `model.conf` | Polygons named in `select.conf` |
| --- | --- | --- |
| `albania` | `global_italy_vs30_clobber.grd` | `albania.wkt`, `scr.wkt`, `europe_share.wkt` |
| `belgium` | `global_italy_vs30_clobber.grd` | `mob.wkt`, `lgz.wkt`, `rvrs.wkt`, `belgium.wkt`, `europe_share.wkt` |
| `croatia` | `global_italy_vs30_clobber.grd` | Common polygons |
| `france` | `global_italy_vs30_clobber.grd` | Common polygons |
| `greece` | `Hellas-geology_18-30_34-43_30s_NoNan.grd` | `greece.wkt`, `europe_share.wkt` |
| `italy` | `global_italy_vs30_clobber.grd` | Common polygons plus `volcanic_italy.wkt`, `sicily_area.wkt`, `italy.wkt` |
| `romania` | `global_italy_vs30_clobber.grd` | `carpathians.wkt`, `europe_share.wkt` |
| `slovenia` | `global_italy_vs30_clobber.grd` | Common polygons |
| `switzerland` | `null_vs30.grd` | `swiss_foreland.wkt`, `swiss_alpine.wkt` |

Keep the grid chosen for the profile. In particular, `global_vs30.grd` and
`global_italy_vs30_clobber.grd` are different datasets.

### Place the files and update the paths

Wait for calculations using the profile to finish before making changes.
Correct only the paths that need attention. For Italy, edit the copies under
`runtime/shakemap/data/regional/italy/`.

1. **Ground conditions.** If the approved grid is missing, you can copy it to
   `runtime/shakemap/data/regional/global_italy_vs30_clobber.grd`. To use
   this location, set `[data] vs30file` in `model.conf` to
   `/runtime/shakemap/data/regional/global_italy_vs30_clobber.grd`.
   Multiple profiles can use the same approved file. Avoid adding a shared
   folder directly under `regional/` because ShakeMap lists folders as profiles.
2. **Topography.** If the global grid is the intended map background, reuse it.
   In `products.conf`, set `[products][mapping][layers] topography` to
   `/runtime/shakemap/data/global/topo/topo_30sec.grd`.
3. **Polygons.** If you need to supply your own layers, copy the complete set for Italy into
   `runtime/shakemap/data/regional/italy/layers/`. In `select.conf`, set
   `[layers] layer_dir` to `/runtime/shakemap/data/regional/italy/layers`.
   The default `<INSTALL_DIR>/data/layers` points inside each calculation's
   private directory. It cannot see newly copied polygons there automatically.

Older installations can contain paths under a previous container user's
home. Edit only your active configuration after backing it up. Both containers
see host `runtime/` as `/runtime/`.
Make sure user and group `1000:1000` can read the files. Keep these polygons
separate from the [boundaries PyFinder uses to choose a profile](installation-and-operations.md#regional-configuration).

### Check models and run a regional test

Review the classes and Python modules in `modules.conf` against the installed
image. Some examples use older `shakelib` paths. Confirm each model is compatible
before changing its import path or [adding a model to the image](installation-and-operations.md#install-additional-shakemap-models).

- **Belgium** has a spelling error in the bundled `Fcea10` module path
  (`openquake.hazrdlib`). Verify the correct module and class for your release.
- **Greece** uses `Bea20` (`BooreEtAl2020`). **Italy** selects `OFM22` in several
  areas. Confirm the required implementations are installed.
- **Switzerland** requires the selected EF2013 models and `FM11_CH`. The bundled
  profile enables generic amplification. The service currently cannot copy
  those files into each calculation's `data/GenericAmpFactors` directory.
  Copying them into `runtime/` alone is insufficient. This profile needs
  additional service support and review of its site model. Do not invent a
  substitute grid or disable amplification to clear a warning.

After changes, repeat the [profile check](#check-what-shakemap-already-has).
Once the findings are resolved, [submit a representative regional event](verification.md#run-one-representative-calculation).
A successful global test or a listed profile does not establish regional accuracy.

## Replace an existing grid

Use this only for deliberate replacements. Save any existing files you need
first. Staging writes checked copies beside the active grids, for example
`.global_vs30.grd.staged`. Staging again can replace an earlier staged copy.

- **Download both replacements** with `make data DATA_ACTION=stage`.
- **Use local replacements** by adding `DATA_ACTION=stage` to the
  [command for copying files](#import-only-the-grids). Supply only the grids you want to replace.
  With a local source, staging leaves the other grid alone.

[Inspect the grids](#inspect-existing-grids) before finalizing, especially
after Ctrl+C. Finalization activates **all** pending replacements, including
one left from an earlier command. The `validate` command checks only active
grids.

To decline a pending replacement, wait until no data command, install
or finalization is running. Move only the unwanted hidden file
(`.global_vs30.grd.staged` or `.topo_30sec.grd.staged`) to a safe location
outside `runtime/`. Inspect again and confirm `"staged": false` for that grid.
Leave the files unchanged during installation and finalization. If the
installer reports a change, inspect the files and repeat the command after review.

> **Before finalizing again**, [stop a running deployment safely](installation-and-operations.md#stop-and-restart)
> with `make stop`. Keep PyFinder stopped. Finalization controls ShakeMap
> alone. It can replace the container, activates staged grids and archives
> the preceding test. A later failure can leave ShakeMap unavailable with
> the new grids already installed. Never run `make verify-native` at the same time.

Run `make finalize COMPONENT=shakemap` when ready. It checks the newly active
grids. After it succeeds, recheck affected profiles before
[resuming PyFinder](installation-and-operations.md#stop-and-restart).
