from __future__ import annotations

from pathlib import Path

from common.generators.synthea import SyntheaConfig, SyntheaRunner


def test_build_command_basic():
    cfg = SyntheaConfig(jar=Path("/synthea.jar"), output_dir=Path("/out"), seed=5, population=100)
    cmd = SyntheaRunner(cfg).build_command()
    assert cmd[:7] == ["java", "-jar", "/synthea.jar", "-s", "5", "-p", "100"]
    assert "--exporter.baseDirectory=/out" in cmd


def test_build_command_state_city_positional():
    cfg = SyntheaConfig(jar=Path("j.jar"), output_dir=Path("o"), state="CA", city="Los Angeles")
    cmd = SyntheaRunner(cfg).build_command()
    assert cmd[-2:] == ["CA", "Los Angeles"]


def test_build_command_age_and_reference_date():
    cfg = SyntheaConfig(
        jar=Path("j.jar"),
        output_dir=Path("o"),
        min_age=18,
        max_age=64,
        reference_date="20240101",
    )
    cmd = SyntheaRunner(cfg).build_command()
    assert "-a" in cmd and "18-64" in cmd
    assert "-r" in cmd and "20240101" in cmd


def test_build_command_modules_dir():
    cfg = SyntheaConfig(jar=Path("j.jar"), output_dir=Path("o"), modules_dir=Path("/mods"))
    cmd = SyntheaRunner(cfg).build_command()
    assert "-d" in cmd and "/mods" in cmd
