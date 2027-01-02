"""#252 — seeded workflows on isolated synthetic sessions."""

import random
from dataclasses import dataclass

import pytest

from ambient import audio, core, reconciliation, store


@dataclass
class Expected:
    # Each part has its own optional WAV. A merge separator has none.
    parts: list[tuple[str | None, str]]
    rev: int

    @property
    def body(self):
        return "".join(text for _, text in self.parts)

    def ranges(self):
        pos = 0
        spans = {}
        for aid, text in self.parts:
            if aid:
                spans[aid] = [pos, pos + len(text)]
            pos += len(text)
        return spans


def verify(sessions, intervals):
    with store.db() as d:
        owners = {}
        assert {r[0] for r in d.execute("select id from sessions")} == set(sessions)
        for sid, expected in sessions.items():
            body = ""
            rev = 0
            for row in d.execute(
                "select rev,payload from ops where sid=? order by rev", (sid,)
            ):
                op = core.Edit.model_validate_json(row["payload"])
                assert op.base == rev
                rev += 1
                assert row["rev"] == rev
                end = op.pos + len(op.before)
                assert end <= len(body) and body[op.pos : end] == op.before
                body = body[: op.pos] + op.insert + body[end:]
            saved = core.session(d, sid)
            assert body == saved["body"] == expected.body
            assert rev == saved["rev"] == expected.rev
            ranges = expected.ranges()
            assert core.anchors(d, sid) == ranges
            state = reconciliation.get_state(d, sid)
            assert state.sid == sid
            assert state.assets == {a: intervals[a] for a in ranges}
            for aid in ranges:
                assert aid not in owners
                owners[aid] = sid
        assert set(owners) == set(intervals)
        assert dict(d.execute("select id,sid from assets")) == owners
        assert {r[0] for r in d.execute("select distinct asset from jobs")} == set(
            owners
        )
        assert not d.execute("pragma foreign_key_check").fetchall()


@pytest.mark.parametrize("seed", [17, 252, 1741, 23917], ids=lambda s: f"seed-{s}")
def test_session_invariants(tmp_path, monkeypatch, seed):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    rng = random.Random(seed)
    sessions = {}
    intervals = {}
    with store.db(True) as d:
        sid = core.create(d)
    current = Expected([], 0)
    sessions[sid] = current
    for i in range(6):
        aid = f"{i + 1:032x}"
        text = f"mot {i}"
        audio.save(bytes([0, i + 1]) * 16000, "mic", float(i), sid=sid, aid=aid)
        with store.db(True) as d:
            core.reconcile(d, sid, aid, "tiny", text)
            d.execute(
                "update jobs set state='completed',result=? where asset=?", (text, aid)
            )
            d.execute(
                "insert into jobs(asset,profile,state,result) values(?,'nano','completed',?)",
                (aid, f"version {i}"),
            )
            state = reconciliation.get_state(d, sid)
            intervals[aid] = reconciliation.ReferenceInterval(
                start_sample=i * 16000,
                end_sample=(i + 1) * 16000,
                confidence=1,
                provenance="synthetic",
            )
            state.assets[aid] = intervals[aid]
            reconciliation.save_state(d, state)
        current.parts.append((aid, ("\n" if i else "") + text))
        current.rev += 1
        verify(sessions, intervals)

    protected = set()
    for step in range(4):
        actions = ["correction", "version", "resume", "retry"]
        rng.shuffle(actions)
        for action in [*actions, "split", "merge"]:
            print(f"seed={seed} step={step} action={action}")
            if action == "retry":
                store.init()
            else:
                with store.db(True) as d:
                    if action == "resume":
                        assert core.continue_session(d, sid) == current.rev
                        with pytest.raises(core.Conflict):
                            core.continue_session(d, sid)
                        # Simulate the five-minute inactivity timeout.
                        d.execute("update sessions set active=null where id=?", (sid,))
                    elif action == "split":
                        cut = rng.choice(
                            [i for i, (aid, _) in enumerate(current.parts) if i and aid]
                        )
                        pos = sum(len(t) for _, t in current.parts[:cut])
                        other = core.split(d, sid, pos)
                        sessions[other] = Expected(current.parts[cut:], 1)
                        current.parts = current.parts[:cut]
                        current.rev += 1
                    elif action == "merge":
                        core.merge(d, other, sid)
                        sessions[other].parts.extend([(None, "\n"), *current.parts])
                        sessions[other].rev += 1
                        sessions[sid] = Expected(
                            [(None, current.body)], current.rev + 1
                        )
                        sid = other
                        current = sessions[sid]
                        for corrected in sorted(protected):
                            with pytest.raises(ValueError, match="HUMAN_EDIT_CONFLICT"):
                                core.select_asset_version(d, sid, corrected, "tiny")
                    else:
                        i = rng.choice(
                            [
                                i
                                for i, (aid, _) in enumerate(current.parts)
                                if aid and aid not in protected
                            ]
                        )
                        aid, old = current.parts[i]
                        leading = "\n" if old.startswith("\n") else ""
                        if action == "correction":
                            text = leading + rng.choice(
                                ["Été 🐦", "! note", "#mot", "écrit"]
                            )
                            op = core.Edit(
                                oid=f"edit-{step}",
                                base=current.rev,
                                pos=current.ranges()[aid][0],
                                before=old,
                                insert=text,
                            )
                            core.change(d, sid, op)
                            assert core.change(d, sid, op) == current.rev + 1
                            protected.add(aid)
                        else:
                            profile = (
                                "tiny" if old.strip().startswith("version") else "nano"
                            )
                            text = (
                                leading
                                + ("mot " if profile == "tiny" else "version ")
                                + str(int(aid, 16) - 1)
                            )
                            core.select_asset_version(d, sid, aid, profile)
                        current.parts[i] = (aid, text)
                        current.rev += 1
            verify(sessions, intervals)
