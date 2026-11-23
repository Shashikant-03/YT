import numpy as np
import pytest

from autopilot import clipper, render


def test_audio_rule():
    # The user's rule: game sound stays; music or creator talk gets our song.
    assert clipper.decide_audio(0.0, 0.0, commentary=False, has_audio=True) == "keep"
    assert clipper.decide_audio(0.0, 0.9, commentary=False, has_audio=True) == "keep"  # in-game dialogue
    assert clipper.decide_audio(0.0, 0.9, commentary=True, has_audio=True) == "song"   # creator talking
    assert clipper.decide_audio(0.5, 0.0, commentary=False, has_audio=True) == "song"  # radio / background music
    assert clipper.decide_audio(0.0, 0.0, commentary=False, has_audio=False) == "song"


def test_candidates_are_loud_and_separate():
    loud = np.full(600, -40.0)
    loud[100:150] = -10
    loud[400:450] = -12
    cands = clipper.candidates(600.0, loud, [120.0, 410.0], n=2)
    starts = sorted(c["start"] for c in cands)
    assert len(cands) == 2 and abs(starts[0] - 100) <= 5 and abs(starts[1] - 400) <= 5
    assert clipper.candidates(30.0, np.zeros(30), []) == [{"id": 0, "start": 0.0, "end": 30.0, "score": 0.0}]


def test_reframe_modes():
    assert render.reframe("full").endswith("crop=1080:1920")
    assert "boxblur" in render.reframe("fit")
    split = render.reframe("split", [0.7, 0.05, 0.25, 0.3])
    assert "crop=iw*0.2500:ih*0.3000:iw*0.7000:ih*0.0500" in split and "vstack" in split
    assert render.reframe("split", []) == render.reframe("full")  # no facecam -> plain crop


def test_remix_chain():
    chain = render.remix("slowed_reverb", 30)
    assert "asetrate=38808" in chain and "atrim=0:30.00" in chain and "afade=t=out:st=28.50" in chain
    assert render.remix("nonsense", 10).startswith(render.PRESETS["clean"])


def test_caption_chunks_cover_the_voice():
    chunks = render.caption_chunks("one two three four five six seven", 0.4, 3.0)
    assert [c[2] for c in chunks] == ["one two three", "four five six", "seven"]
    assert chunks[0][0] == 0.4 and abs(chunks[-1][1] - 3.4) < 1e-9


def test_ass_and_srt(tmp_path):
    ass = render.ass_file(tmp_path / "a.ass", [(0, 2.5, "big {jump}", "hook"), (61.25, 62, "line", "cap")], "Noto Sans", 1080, 1920)
    text = ass.read_text()
    assert "Dialogue: 0,0:00:00.00,0:00:02.50,hook,,0,0,0,,BIG (JUMP)" in text
    assert "0:01:01.25" in text
    srt = render.srt_file(tmp_path / "a.srt", [(0.4, 1.5, "hello"), (61.0, 62.25, "there")]).read_text()
    assert "1\n00:00:00,400 --> 00:00:01,500\nhello" in srt and "00:01:01,000 --> 00:01:02,250" in srt


def test_pick_song(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "MUSIC", tmp_path)
    with pytest.raises(RuntimeError):
        render.pick_song("hype", {"clean": 1}, seed=1)
    (tmp_path / "a.mp3").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("not audio")
    song, preset = render.pick_song("hype", {"clean": 1, "sped_up": 0}, seed=1)
    assert song["file"].endswith("a.mp3") and preset == "clean"
