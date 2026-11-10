import subprocess
import sys

from pychain.cli import main


def run_process(*args):
    return subprocess.run(
        [sys.executable, "-m", "pychain", *args], capture_output=True, text=True, encoding="utf-8"
    )


def test_wallet_is_created_once_and_never_overwritten(tmp_path, capsys):
    wallet = tmp_path / "wallet.pem"
    assert main(["wallet", "new", str(wallet)]) == 0
    first = wallet.read_bytes()
    assert main(["wallet", "new", str(wallet)]) == 1
    assert wallet.read_bytes() == first
    assert "already exists" in capsys.readouterr().err


def test_wallet_address_matches_what_new_printed(tmp_path, capsys):
    wallet = tmp_path / "w.pem"
    main(["wallet", "new", str(wallet)])
    printed = capsys.readouterr().out.split("address: ")[1].strip()
    main(["wallet", "address", str(wallet)])
    assert capsys.readouterr().out.strip() == printed


def test_broken_wallet_file_gives_a_clean_error(tmp_path, capsys):
    wallet = tmp_path / "w.pem"
    wallet.write_text("garbage")
    assert main(["wallet", "address", str(wallet)]) == 1
    assert "not a valid wallet" in capsys.readouterr().err


def test_full_flow_through_the_cli(start_node, tmp_path, capsys):
    node = start_node()
    alice, bob = tmp_path / "alice.pem", tmp_path / "bob.pem"
    main(["wallet", "new", str(alice)])
    main(["wallet", "new", str(bob)])
    capsys.readouterr()
    main(["wallet", "address", str(bob)])
    bob_address = capsys.readouterr().out.strip()

    assert main(["mine", "--node", node.url, "--wallet", str(alice)]) == 0
    assert (
        main(
            [
                "send",
                "--node",
                node.url,
                "--wallet",
                str(alice),
                "--to",
                bob_address,
                "--amount",
                "15",
            ]
        )
        == 0
    )
    assert main(["mine", "--node", node.url, "--wallet", str(alice)]) == 0
    capsys.readouterr()
    assert main(["balance", "--node", node.url, str(alice)]) == 0
    assert "balance 85" in capsys.readouterr().out
    assert main(["balance", "--node", node.url, bob_address]) == 0
    assert "balance 15" in capsys.readouterr().out
    assert main(["chain", "--node", node.url]) == 0
    assert "#2" in capsys.readouterr().out


def test_overspending_is_a_clean_error(start_node, tmp_path, capsys):
    node = start_node()
    wallet = tmp_path / "w.pem"
    main(["wallet", "new", str(wallet)])
    capsys.readouterr()
    code = main(
        ["send", "--node", node.url, "--wallet", str(wallet), "--to", "a" * 40, "--amount", "5"]
    )
    assert code == 1
    assert "error:" in capsys.readouterr().err


def test_unreachable_node_is_a_clean_error():
    result = run_process("status", "--node", "http://127.0.0.1:9")
    assert result.returncode == 1
    assert "cannot reach" in result.stderr
    assert "Traceback" not in result.stderr


def test_help_runs_as_a_module():
    result = run_process("--help")
    assert result.returncode == 0
    assert "wallet" in result.stdout
