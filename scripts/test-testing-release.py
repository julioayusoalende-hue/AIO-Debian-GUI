#!/usr/bin/env python3
"""Comprobar el versionado de pruebas y su aislamiento del paquete estable."""
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

root = Path(__file__).resolve().parent.parent


def run(*args, cwd, check=True):
    return subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=check)


with tempfile.TemporaryDirectory() as directory:
    work = Path(directory)
    shutil.copytree(root / "package", work / "package")
    shutil.copytree(root / "assets/testing-icons", work / "assets/testing-icons")
    control = work / "package/DEBIAN/control"
    original = control.read_text()
    current = re.search(r"^Version: (?:\d+:)?(.+)$", original, re.M)
    if not current:
        raise RuntimeError("No se encontró la versión del paquete")
    control.write_text(re.sub(r"^Version: .+$", "Version: 1:1.0.3", original, count=1, flags=re.M))
    for path, old, new in [
        (work / "package/usr/lib/aio-debian-gui/aio_core/scheduler.py",
         f"VERSION = '{current[1]}'", "VERSION = '1.0.3'"),
        (work / "package/usr/lib/aio-debian-gui/aio-debian-gui-helper",
         f"HELPER_VERSION={current[1]}", "HELPER_VERSION=1.0.3"),
    ]:
        text = path.read_text()
        if text.count(old) != 1:
            raise RuntimeError(f"Versión incompatible en {path}")
        path.write_text(text.replace(old, new))
    (work / "CHANGELOG.md").write_text(
        "## 1.0.4\n\n- Novedades testing\n\n## 1.0.3\n\n- Novedades estables\n",
        encoding="utf-8",
    )
    (work / "scripts").mkdir()
    for name in ("build-deb.sh", "testing-version.sh"):
        shutil.copy(root / "scripts" / name, work / "scripts" / name)

    def version(tag, stable, number, attempt, check=True):
        return run("bash", "scripts/testing-version.sh", tag, stable, number, attempt,
                   cwd=work, check=check)

    assert version("v1.0.3", "1:1.0.3", "1", "1").stdout.strip() == "1.0.4~testing.1.1"
    assert version("v1.0.4", "1:1.0.4", "12", "2").stdout.strip() == "1.0.5~testing.12.2"
    # Salto de minor/major en el control: las pruebas se basan en la nueva versión.
    control.write_text(re.sub(r"^Version: .+$", "Version: 1:1.1.0", original, count=1, flags=re.M))
    assert version("v1.0.3", "1:1.0.3", "7", "1").stdout.strip() == "1.1.0~testing.7.1"
    control.write_text(re.sub(r"^Version: .+$", "Version: 1:2.0.0", original, count=1, flags=re.M))
    assert version("v1.0.3", "1:1.0.3", "7", "1").stdout.strip() == "2.0.0~testing.7.1"
    control.write_text(re.sub(r"^Version: .+$", "Version: 1:1.0.3", original, count=1, flags=re.M))
    for args in [("v1.0.3-rc1", "1:1.0.3", "1", "1"),
                 ("v1.0.3", "2:1.0.3", "1", "1"),
                 ("v1.0.3", "1:1.0.2", "1", "1"),
                 ("v1.0.3", "1:1.0.3", "0", "1")]:
        assert version(*args, check=False).returncode != 0

    before = (work / "package/DEBIAN/control").read_text()
    run("bash", "scripts/build-deb.sh", "--testing-version", "1.0.4~testing.1.1", cwd=work)
    deb = work / "dist/aio-debian-gui_1.0.4~testing.1.1_all.deb"
    assert run("dpkg-deb", "-f", str(deb), "Version", cwd=work).stdout.strip() == "1:1.0.4~testing.1.1"
    run("dpkg", "--compare-versions", "1:1.0.3", "lt", "1:1.0.4~testing.1.1", cwd=work)
    run("dpkg", "--compare-versions", "1:1.0.4~testing.1.1", "lt", "1:1.0.4~testing.2.1", cwd=work)
    run("dpkg", "--compare-versions", "1:1.0.4~testing.1.1", "lt", "1:1.0.4", cwd=work)
    run("dpkg-deb", "-x", str(deb), str(work / "extracted"), cwd=work)
    shutil.copytree(root / "ayusos-control-center/package", work / "ayusos-control-center/package")
    shutil.copy(root / "ayusos-control-center/build-deb.sh", work / "ayusos-control-center")
    companion_control = work / "ayusos-control-center/package/DEBIAN/control"
    companion_control.write_text(re.sub(r"^Version: .+$", "Version: 1.0.3", companion_control.read_text(), count=1, flags=re.M))
    for aio_version in ("1:1.0.4~testing.1.1", "1:1.0.4"):
        companion = work / "ayusos-control-center"
        run("bash", "build-deb.sh", "--aio-release-version", aio_version, cwd=companion)
        public_version = aio_version.split(":")[1]
        companion_deb = companion / "dist" / f"ayusos-control-center_{public_version}_all.deb"
        assert run("dpkg-deb", "-f", str(companion_deb), "Version", cwd=work).stdout.strip() == public_version
        assert run("dpkg-deb", "-f", str(companion_deb), "Depends", cwd=work).stdout.startswith(
            f"aio-debian-gui (>= {aio_version}),"
        )
    assert run("bash", "build-deb.sh", "--aio-release-version", "1.0.4~beta",
               cwd=companion, check=False).returncode == 2

    notes = work / "extracted/usr/share/aio-debian-gui/release-notes.txt"
    assert notes.read_text(encoding="utf-8") == "1.0.4~testing.1.1\n• Novedades testing\n"
    metainfo = next((work / "extracted/usr/share/metainfo").glob("*.metainfo.xml"))
    component = ET.parse(metainfo).getroot()
    assert component.findtext("project_license") == "GPL-3.0-or-later"
    assert component.findtext("launchable") == "aio-debian-gui.desktop"
    release = component.find("releases/release")
    assert release.get("version") == "1.0.4~testing.1.1"
    assert release.get("type") == "development"
    assert release.findtext("description/ul/li") == "Novedades testing"
    assert int(run("dpkg-deb", "-f", str(deb), "Installed-Size", cwd=work).stdout) > 0
    core = work / "extracted/usr/lib/aio-debian-gui"
    assert "VERSION = '1.0.4~testing.1.1'" in (core / "aio_core/scheduler.py").read_text()
    assert "HELPER_VERSION=1.0.4~testing.1.1" in (core / "aio-debian-gui-helper").read_text()
    testing_usr = work / "extracted/usr"
    assert 'APP_ICON_NAME = "aio-debian-gui-testing"' in (testing_usr / "bin/aio-debian-gui").read_text()
    desktop = Path("share/applications/aio-debian-gui.desktop")
    policy = Path("share/polkit-1/actions/es.aiodebian.gui.policy")
    assert "Icon=aio-debian-gui-testing" in (testing_usr / desktop).read_text().splitlines()
    assert ET.parse(testing_usr / policy).findtext(".//icon_name") == "aio-debian-gui-testing"
    clock = testing_usr / "lib/aio-debian-gui/aio-clock-enable"
    assert clock.stat().st_mode & 0o777 == 0o755
    clock_action = ET.parse(testing_usr / policy).find("./action[@id='es.aiodebian.gui.reloj']")
    assert clock_action.findtext("annotate") == "/usr/lib/aio-debian-gui/aio-clock-enable"
    assert [clock_action.findtext(f"defaults/allow_{key}") for key in ("any", "inactive", "active")] == [
        "no", "no", "yes",
    ]
    assert (work / "package/DEBIAN/control").read_text() == before
    assert run("bash", "scripts/build-deb.sh", "--testing-version", "1.0.4", cwd=work, check=False).returncode != 0
    run("bash", "scripts/build-deb.sh", cwd=work)
    stable_deb = work / "dist/aio-debian-gui_1.0.3_all.deb"
    assert run("dpkg-deb", "-f", str(stable_deb), "Version", cwd=work).stdout.strip() == "1:1.0.3"
    run("dpkg-deb", "-x", str(stable_deb), str(work / "stable"), cwd=work)
    stable_metainfo = work / "stable/usr/share/metainfo" / metainfo.name
    stable_release = ET.parse(stable_metainfo).find("releases/release")
    assert stable_release.get("version") == "1.0.3" and stable_release.get("type") == "stable"
    assert stable_release.findtext("description/ul/li") == "Novedades estables"

    stable_usr = work / "stable/usr"
    assert 'APP_ICON_NAME = "aio-debian-gui"' in (stable_usr / "bin/aio-debian-gui").read_text()
    assert "Icon=aio-debian-gui" in (stable_usr / desktop).read_text().splitlines()
    assert ET.parse(stable_usr / policy).findtext(".//icon_name") == "aio-debian-gui"
    for size in (48, 64, 128, 256, 512):
        folder = Path(f"share/icons/hicolor/{size}x{size}/apps")
        stable_path = folder / "aio-debian-gui.png"
        testing_path = folder / "aio-debian-gui-testing.png"
        stable_icon = (stable_usr / stable_path).read_bytes()
        testing_icon = (testing_usr / testing_path).read_bytes()
        assert stable_icon == (root / "package/usr" / stable_path).read_bytes()
        assert testing_icon == (root / "assets/testing-icons" / testing_path.relative_to("share/icons/hicolor")).read_bytes()
        assert stable_icon != testing_icon
        assert not (stable_usr / testing_path).exists() and not (testing_usr / stable_path).exists()

print("✔ versionado testing y aislamiento del paquete estable")
