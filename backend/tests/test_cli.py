import pytest

from ctrt import cli


def test_help_lists_every_planned_command(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for command in ["migrate", *cli.STUBS]:
        assert command in out


def test_stub_says_which_worker_owns_it(capsys):
    assert cli.main(["import-weather"]) == 1
    assert "not implemented (W9)" in capsys.readouterr().err


def test_command_is_required():
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == 2


def test_registered_module_replaces_its_stub(monkeypatch, capsys):
    import types

    def register(subparsers):
        p = subparsers.add_parser("import-weather")
        p.set_defaults(func=lambda args: 7)

    fake = types.ModuleType("fake_collector_cli")
    fake.register = register
    monkeypatch.setitem(__import__("sys").modules, "fake_collector_cli", fake)
    monkeypatch.setattr(cli, "MODULES", [*cli.MODULES, "fake_collector_cli"])
    assert cli.main(["import-weather"]) == 7


def test_missing_module_is_skipped_but_broken_module_is_not(monkeypatch, tmp_path):
    (tmp_path / "broken_cli_mod.py").write_text("import not_a_real_dependency_xyz\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(cli, "MODULES", ["ctrt.nonexistent.cli"])
    cli.build_parser()  # a module that does not exist yet is fine
    monkeypatch.setattr(cli, "MODULES", ["broken_cli_mod"])
    with pytest.raises(ModuleNotFoundError):
        cli.build_parser()  # a module whose own import fails is a real error
