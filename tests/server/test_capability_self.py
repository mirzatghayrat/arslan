from server.orchestrator import answer_rules, arslan


def test_arslan_prompt_says_how_it_really_works():
    """0.1.48: the self-description matches the real toolset — the terminal is the
    general hand, deliverables are files in Arslan's folder, act now, try another route
    — and it no longer claims Arslan cannot make files."""
    txt = arslan._ANSWER_STABLE_PREFIX
    for must in ("run_command", "~/Arslan", "background work or a scheduled task that a tool really started",
                 "list_my_capabilities", "never claim a tool you don't have", "Never type a password"):
        assert must in txt, must
    assert "PPT/PDF" not in txt and "分身" not in txt




def test_handle_answer_assembles_capability_self():
    # The answer path builds `system` from stable_prefix + volatile_suffix; assert that what Arslan says of
    # its tools and itself is actually spliced into the assembled system. The prompt-cache reorder (spec
    # 2026-07-13) moved the assembly into the pure helper _build_answer_system, so assert on its real output.
    system = arslan._build_answer_system()
    for piece in (answer_rules.HOW_YOU_WORK, answer_rules.YOUR_TOOLS, answer_rules.ABOUT_YOURSELF):
        assert piece in system
        assert piece in system.stable  # it's a byte-stable cacheable guard
