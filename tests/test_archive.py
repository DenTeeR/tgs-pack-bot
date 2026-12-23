import gzip
import io
import zipfile

import pytest

from packbot.archive import ArchiveError, check_tgs, find_emoji, read_archive

from .fake_telegram import tgs, zipped


def test_good_files_keep_natural_order_and_their_emoji():
    archive = read_archive(zipped({
        "pack/10.tgs": tgs(10), "pack/2_😂🔥.tgs": tgs(2), "pack/1.TGS": tgs(1),
        "__MACOSX/pack/._1.tgs": b"junk", "pack/.DS_Store": b"x", "pack/readme.txt": b"x",
    }))
    assert [file.name for file in archive.files] == ["1.TGS", "2_😂🔥.tgs", "10.tgs"]
    assert archive.files[1].emoji == ("😂", "🔥")
    assert archive.rejected == [] and archive.ignored == 1


@pytest.mark.parametrize("data, reason", [
    (b"not gzip", "خرابه"),
    (gzip.compress(b"not json"), "خرابه"),
    (gzip.compress(b"[1]"), "خرابه"),
    (tgs()[:-20], "خرابه"),
    (tgs(w=100, h=100), "۱۰۰×۱۰۰"),
    (tgs(op=300), "۵.۰ ثانیه"),
    (tgs(fr=0), "ناقصه"),
    (tgs(fr=float("nan")), "ناقصه"),
    (tgs(w=None), "ناقصه"),
    (tgs() + b"\0" * 70_000, "۶۴ کیلوبایت"),
    (gzip.compress(b" " * 20_000_000), "غیرعادی"),
])
def test_bad_files_are_explained(data, reason):
    assert reason in check_tgs(data)


@pytest.mark.parametrize("changes", [{}, {"op": 180}, {"op": 181}, {"fr": 30, "op": 90}, {"fr": 60.0, "op": 180.0}])
def test_valid_variants_pass(changes):
    assert check_tgs(tgs(**changes)) is None


def test_duplicates_are_reported_once():
    archive = read_archive(zipped({"a.tgs": tgs(1), "b.tgs": tgs(1)}))
    assert [file.name for file in archive.files] == ["a.tgs"]
    assert [(item.name, item.reason) for item in archive.rejected] == [("b.tgs", "تکراریه")]


def test_utf8_names_without_the_utf8_flag():
    blob = zipped({"X😂.tgs": tgs()})
    raw = bytearray(blob)
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        raw[raw.index(signature) + offset + 1] &= ~0x08
    assert read_archive(bytes(raw)).files[0].emoji == ("😂",)


def test_unusable_zips():
    with pytest.raises(ArchiveError, match="سالمی نیست"):
        read_archive(b"hello")
    with pytest.raises(ArchiveError, match="پیدا نکردم"):
        read_archive(zipped({"a.txt": b"x"}))
    blob = bytearray(zipped({"a.tgs": tgs()}))
    blob[blob.index(b"PK\x03\x04") + 6] |= 1
    blob[blob.index(b"PK\x01\x02") + 8] |= 1
    with pytest.raises(ArchiveError, match="رمز"):
        read_archive(bytes(blob))


def test_damaged_entry_does_not_spoil_the_rest():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("a.tgs", tgs(1))
        bundle.writestr("b.tgs", tgs(2))
    blob = bytearray(buffer.getvalue())
    blob[blob.index(tgs(1)) + 15] ^= 0xFF
    archive = read_archive(bytes(blob))
    assert [file.name for file in archive.files] == ["b.tgs"]
    assert [item.name for item in archive.rejected] == ["a.tgs"]


def test_emoji_are_unique_and_capped():
    assert find_emoji("👍🏽👍🏽 ❤️ 12") == ("👍🏽", "❤️")
    assert len(find_emoji("😀😁😂🤣😃😄😅😆😉😊😋😎😍😘🥰😗😙😚🙂🤗🤩🤔")) == 20
