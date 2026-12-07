"""Lecture rapide des PDF (couche texte) et anciens formats bureautiques (textutil).

Constaté le 08/12 (diag) : extraction 15 s par PDF en moyenne (Docling, jusqu'à 7 min) ; 39 .doc,
15 .odt et 26 .rst ignorés comme « format non pris en charge »."""
import os
import stat
import sys

import pytest
from conftest import ROOT

from penny import extract
from penny.extract import LocalExtractor, Unsupported, pdf_text_layer, usable_text_layer

TEXTE = ("Attestation d'assurance habitation. Contrat numéro 4471, valable du 1er janvier au "
         "31 décembre 2027. Assuré : Jean Dupont, 12 rue des Lilas, Tulle.")


def make_pdf(path, lines):
    """PDF minimal avec une vraie couche texte (police standard Helvetica)."""
    content = "BT /F1 11 Tf 50 780 Td 14 TL " + " ".join(
        "(" + l.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") '" for l in lines) + " ET"
    stream = content.encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(bytes(out))


def test_pdf_avec_texte_lu_sans_docling(tmp_path, monkeypatch):
    pdf = tmp_path / "attestation.pdf"
    make_pdf(pdf, [TEXTE[:60], TEXTE[60:120], TEXTE[120:]])
    layer = pdf_text_layer(pdf)
    assert "Attestation" in layer and "Tulle" in layer and usable_text_layer(layer)
    ex = LocalExtractor()
    monkeypatch.setattr(ex, "_docling", lambda: pytest.fail("Docling ne doit pas être appelé"))
    assert "Contrat numéro 4471" in ex.to_markdown(pdf)


def test_pdf_sans_couche_texte_passe_par_docling(tmp_path, monkeypatch):
    pdf = tmp_path / "scan.pdf"
    make_pdf(pdf, [])
    called = []

    class Doc:
        def export_to_markdown(self):
            return "# Titre\n\n" + TEXTE

    class Conv:
        def convert(self, path):
            called.append(path)
            return type("R", (), {"document": Doc()})()

    ex = LocalExtractor()
    monkeypatch.setattr(ex, "_docling", lambda: Conv())
    assert TEXTE in ex.to_markdown(pdf) and called


@pytest.mark.parametrize("text,ok", [
    (TEXTE, True),
    ("", False),
    ("�" * 50 + TEXTE, False),                 # police mal encodée
    ("(cid:12)(cid:4)(cid:88) " * 20 + TEXTE, False),
    ("12 345 678 90 / 11 22 33 / " * 10, False),     # chiffres seuls : rien d'utile
])
def test_couche_texte_acceptee_ou_non(text, ok):
    assert usable_text_layer(text) is ok


def test_pdf_illisible_ne_plante_pas(tmp_path):
    bad = tmp_path / "abime.pdf"
    bad.write_bytes(b"%PDF-1.4 tronque")
    assert pdf_text_layer(bad) == ""


def _textutil_stub(tmp_path, monkeypatch, body):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    f = bin_dir / "textutil"
    f.write_text("#!/usr/bin/env bash\n" + body)
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(sys, "platform", "darwin")


@pytest.mark.parametrize("ext", [".doc", ".odt", ".rtf"])
def test_anciens_formats_par_textutil(tmp_path, monkeypatch, ext):
    _textutil_stub(tmp_path, monkeypatch, f'echo "{TEXTE}"')
    doc = tmp_path / f"contrat{ext}"
    doc.write_bytes(b"binaire")
    assert TEXTE in LocalExtractor().to_markdown(doc)


def test_textutil_en_echec(tmp_path, monkeypatch):
    _textutil_stub(tmp_path, monkeypatch, "exit 1")
    doc = tmp_path / "abime.doc"
    doc.write_bytes(b"x")
    with pytest.raises(Unsupported, match="conversion_impossible"):
        LocalExtractor().to_markdown(doc)


def test_anciens_formats_hors_mac(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    doc = tmp_path / "contrat.doc"
    doc.write_bytes(b"x")
    with pytest.raises(Unsupported, match="conversion_mac_seulement"):
        LocalExtractor().to_markdown(doc)


def test_rst_lu_comme_texte(tmp_path):
    doc = tmp_path / "notes.rst"
    doc.write_text("Notes\n=====\n\n" + TEXTE)
    assert TEXTE in LocalExtractor().to_markdown(doc)


def test_fichiers_ignores_hier_repris_aujourd_hui(env, monkeypatch, tmp_path):
    """Un .doc classé « format non pris en charge » par une version précédente est repris."""
    from penny.decisions import ANALYSE, Decisions
    from conftest import FakeOneDrive
    from penny.pipeline import Scanner
    files = {"d1": (f"{ROOT}/Vieux/contrat.doc", "ancien contrat")}
    scanner = Scanner(env.conn, FakeOneDrive(files, tmp_path / "od"), LocalExtractor(), env.llm,
                      tmp_path / "s", tmp_path / "m")
    Decisions(env.conn, ROOT).set("", ANALYSE)
    monkeypatch.setattr(extract, "SUPPORTED_EXT", extract.TEXT_EXT | extract.DOCLING_EXT | extract.IMAGE_EXT)
    monkeypatch.setattr("penny.pipeline.SUPPORTED_EXT", extract.SUPPORTED_EXT)
    scanner.scan(ROOT)
    state = env.conn.execute("SELECT state, reason FROM processing p JOIN items i ON i.id = p.item_id "
                             "WHERE i.path LIKE '%contrat.doc'").fetchone()
    assert tuple(state) == ("skipped", "format_non_pris_en_charge")
    monkeypatch.undo()
    _textutil_stub(tmp_path, monkeypatch, f'echo "{TEXTE}"')
    rep = scanner.scan(ROOT)
    state = env.conn.execute("SELECT state FROM processing p JOIN items i ON i.id = p.item_id "
                             "WHERE i.path LIKE '%contrat.doc'").fetchone()
    assert state[0] == "indexed" and rep.processed >= 1
