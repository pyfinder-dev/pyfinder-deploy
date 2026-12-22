# Prepare ShakeMap data

Run commands from `pyfinder-deploy` with the [host tools installed](../README.md#1-prepare-your-workspace-and-host-tools)
and `deployment.env` filled in. All paths below use this checkout's `runtime/`.
You can keep your original downloads elsewhere.

| What you need | Who supplies it | When |
| --- | --- | --- |
| Two global grids, even for a regional installation | [Import your copies](#use-files-you-already-have) or [download missing grids](#download-missing-grids) | Before finalizing ShakeMap |
| Mapping support, STREC and Slab2 data | The image build | Automatic |
| Data for the installation test | [ShakeMap finalization](#installation-test-data) | Automatic unless you supply a local copy |
| Five configuration files for each bundled region | Finalization copies missing profile folders | Review the copies before use |
| Regional grids, polygons and extra models | You and the people responsible for your regional models | [Check the profile requirements](#regional-file-checklist) before building or using it |

## Global grids

The VS30 grid describes ground conditions. The topography grid supplies elevations
for maps. The global installation test needs both, even if you plan to run only
regional calculations.

| File | Destination on the host |
| --- | --- |
| `global_vs30.grd` | `runtime/shakemap/data/global/vs30/global_vs30.grd` |
| `topo_30sec.grd` | `runtime/shakemap/data/global/topo/topo_30sec.grd` |

To see which files already exist and are readable, run the following command.
It makes no changes. If both are in place, go straight to [validation](#validate-the-grids).

```sh
make data COMPONENT=shakemap DATA_ACTION=inspect
```

### Use files you already have

Import just the two grids. Copying an entire older installation could mix
incompatible settings, test data and old results.

For example, if your files are in `shakemap-data-downloaded/data/` beside the
three repositories, run this block unchanged. Otherwise, set `source_dir` to
the full path of the folder containing `vs30/` and `topo/`. If your layout
differs, give each source option the full path to its file.

```sh
source_dir="$(cd .. && pwd -P)/shakemap-data-downloaded/data"
../shakemap-docker/scripts/manage-shakemap-data.sh provision \
  --runtime "$(pwd -P)/runtime" \
  --vs30-source "$source_dir/vs30/global_vs30.grd" \
  --topo-source "$source_dir/topo/topo_30sec.grd" \
  --no-download
```

The helper checks each file before installing it, leaves the originals alone
and reuses valid copies already in place. Keep `--runtime` so the files go into
this deployment. `--no-download` prevents network requests for these grids.

**Have only one file?** Omit the other source line. If the other grid is
missing from the destination and you want the helper to download it, also omit
`--no-download` and the preceding line's trailing `\`.

### Download missing grids

If you have no local copies to import, let the helper fetch missing grids from
USGS. It checks the downloads and reuses valid files already installed.

```sh
make data COMPONENT=shakemap DATA_ACTION=provision
```

### Validate the grids

After either method, check both files against the sizes and checksums recorded
for this release. Reading both complete files can take time.

```sh
make data COMPONENT=shakemap DATA_ACTION=validate
```

- **`pinned_integrity_valid: true`** means both grids match. Continue with
  [finalization in step 4](../README.md#start-shakemap-and-run-the-global-test)
  on a new installation.
- **A failed check** lists the path, reason and `corrective_action`. Check the
  location and read permissions first. Provisioning leaves an invalid existing
  file in place. [Replace it deliberately](#replace-an-existing-grid) if needed.

### Installation test data

Normally, `make finalize COMPONENT=shakemap` prepares the test package for the
image version. It can download files even if you imported both grids locally.
It reuses a valid package already in place. Keep test grids separate from
the two global grids and from regional data.

If you have the original test downloads, first list the required files. This
example uses the current ShakeMap 4.5.0 image. For another release, use its
matching checkout and image version in the destination folder.

```sh
test_tool=../shakemap-docker/scripts/prepare-shakemap-verification-data.py
python "$test_tool" list-sources
```

Arrange the files under a folder of your choice using each listed `manual_path`.
Replace `/path/to/test-sources` with that folder. In the same terminal, run the
import before finalization.

```sh
python "$test_tool" prepare --source-dir /path/to/test-sources \
  --destination runtime/shakemap/data/test/4.5.0
```

Look for `prepared` or `already-valid`. If you have an installed package in that
location, you can check it directly with
`python "$test_tool" validate --destination runtime/shakemap/data/test/4.5.0`.
Preserve incompatible packages separately. Renaming an older release does not
make it compatible.

## Regional file checklist

Use this section for the profiles you intend to run. A bundled profile is a
starting point. The global download helper supplies **none** of the extra
regional grids, model code or polygons. Get the approved versions from the
profile owner and record their source and checksums. Keep your original copies.

### Choose the files

Before building, inspect the examples in `../shakemap-docker/regional-configs/`.
For example, open `italy/modules.conf` there to check which models the image
will need. After finalization, edit the copies in the deployment directory.

| Profile | What to put in `runtime/shakemap/data/regional/<profile>/` |
| --- | --- |
| Bundled | Leave the folder absent until finalization copies it from the image. Even an empty existing folder prevents this copy. |
| Custom | Copy `gmpe_sets.conf`, `model.conf`, `modules.conf`, `products.conf` and `select.conf` from your approved configuration or adapt a complete example. |
| Already installed | Back up the existing files before editing. Supply any missing files yourself. Finalization skips existing folders. |

The table lists the files named by the bundled configurations. Each also uses
`topo_30sec.grd` for mapping. For a modified profile, follow its actual settings.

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

With ShakeMap running, check the files it can already read. This example uses
Italy and the default host port. Substitute your profile and port.

```sh
shake-in-docker --url http://127.0.0.1:9010 check --configuration italy
```

In `findings`, look for entries with `key` set to `layer_dir`. Check the
`resolved_path` and `status` for each polygon. An `OK` means the file is
readable. Check its contents and suitability separately.

Wait for calculations using the profile to finish before making changes.
For Italy, edit the copies under `runtime/shakemap/data/regional/italy/`.

1. **Ground conditions.** Copy the approved grid to
   `runtime/shakemap/data/regional/global_italy_vs30_clobber.grd`. In `model.conf`,
   set `[data] vs30file` to
   `/home/sysop/runtime/shakemap/data/regional/global_italy_vs30_clobber.grd`.
   Multiple profiles can use the same approved file. Avoid adding a shared
   folder directly under `regional/` because ShakeMap lists folders as profiles.
2. **Topography.** If the global grid is the intended map background, reuse it.
   In `products.conf`, set `[products][mapping][layers] topography` to
   `/home/sysop/runtime/shakemap/data/global/topo/topo_30sec.grd`.
3. **Polygons.** If you need to supply your own layers, copy the complete set for Italy into
   `runtime/shakemap/data/regional/italy/layers/`. In `select.conf`, set
   `[layers] layer_dir` to `/home/sysop/runtime/shakemap/data/regional/italy/layers`.
   The default `<INSTALL_DIR>/data/layers` points inside each calculation's
   private directory. It cannot see newly copied polygons there automatically.

Replace old `/home/shake/shakemap_data/...` references with the intended paths
inside the container. Both containers see host `runtime/` as `/home/sysop/runtime/`.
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

For missing files, compare the reported path with the mounted location. For
missing models, check imports. Resolve unknowns with the profile owner.
Repeat the [file check](#place-the-files-and-update-the-paths), then
[submit a representative regional event](../README.md#run-one-representative-calculation).
A successful global test or a listed profile does not establish regional accuracy.

## Replace an existing grid

Use this only for deliberate replacements. Save any existing files you need
first. Staging writes checked copies beside the active grids, for example
`.global_vs30.grd.staged`. Staging again can replace an earlier staged copy.

- **Download both replacements** with `make data COMPONENT=shakemap DATA_ACTION=stage`.
- **Use local replacements** with the [import example](#use-files-you-already-have).
  Change `provision` to `stage`, keep `--no-download` and include only the
  source options for the grids you want to replace.

Review all staged files before proceeding. Validation checks the active grids
until finalization activates the replacements.

> **Before finalizing again**, stop incoming submissions and wait for accepted
> jobs to finish. Finalization can replace the service container, activates
> staged grids and overwrites the previous `shakemap-docker-verification`
> calculation. A later failure can leave the service unavailable with the new
> grids already installed.

Run `make finalize COMPONENT=shakemap` when ready. After it succeeds, [validate
the active grids](#validate-the-grids) and recheck affected profiles before
[resuming PyFinder](installation-and-operations.md#stop-and-restart).
