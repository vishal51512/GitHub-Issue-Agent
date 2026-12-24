from issuepilot.intelligence import embed, local, nearest


def test_quality():
    labeled = {
        "Crash on login": "Bug",
        "Add CSV export": "Feature Request",
        "Improve settings": "Enhancement",
        "Fix docs": "Documentation",
        "XSS vulnerability": "Security",
        "Slow startup": "Performance",
        "How can I deploy?": "Question",
        "General discussion": "Other",
        "App exits unexpectedly": "Bug",
        "Speed up queries": "Performance",
    }
    correct = sum(local({"title": t}).category == c for t, c in labeled.items())
    print("classification", correct, len(labeled))
    assert correct >= 8
    pairs = [
        ("Crash when signing in", "App crashes during sign in", True),
        ("Cannot export CSV", "CSV export fails", True),
        ("Slow startup", "Fix footer typo", False),
        ("Reset password", "Add color picker", False),
    ]
    vectors = embed([s for a, b, _ in pairs for s in (a, b)])
    scores = [nearest([v], w, 1)[0][1] for v, w in zip(vectors[::2], vectors[1::2])]
    print("duplicate cosine", scores)
    assert sum((s >= 0.85) == p[2] for s, p in zip(scores, pairs)) >= 3


def test_parsers():
    from issuepilot.index import parse, valid

    for ext, src in {
        "js": "function signIn() {}",
        "ts": "function signIn(): void {}",
        "py": "def signIn(): pass",
        "java": "class Auth { void signIn() {} }",
        "cpp": "void signIn() {}",
    }.items():
        assert any(s["name"] == "signIn" for s in parse("app." + ext, src)["symbols"])
    assert not valid("../secret")
