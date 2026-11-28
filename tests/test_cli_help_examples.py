import re
import shlex
from pathlib import Path

import pytest

from reviso_cli.cli import build_parser, main


@pytest.mark.parametrize("command", [[], ["publish"]])
def test_publish_guidance_opens_update_help(command, capsys):
    with pytest.raises(SystemExit) as result:
        main([*command, "--help"])
    assert result.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    target, = re.findall(r"`reviso ([^`]+)`", help_text)
    with pytest.raises(SystemExit) as result:
        main(shlex.split(target))
    assert result.value.code == 0
    assert capsys.readouterr().out.startswith("usage: reviso update ")


def test_readme_cli_examples_parse():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text()
    parser = build_parser()
    for block in re.findall(r"```bash\n(.*?)```", readme, re.DOTALL):
        for line in block.replace("\\\n", " ").splitlines():
            if line.startswith("reviso "):
                args = parser.parse_args(shlex.split(line, comments=True)[1:])
                if args.cmd in {"update", "rollback"}:
                    assert args.base_version_id
