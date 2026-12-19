from chess_trainer.bot.strength import glicko_step, _rd_now, RD_MIN, VOL_START


def test_steps_shrink_as_rd_shrinks():
    r, rd, vol = 1600.0, 350.0, VOL_START
    steps = []
    for s in (1, 0) * 15:
        new, rd, vol = glicko_step(r, rd, r, s, vol)
        steps.append(abs(new - r))
        r = new
    assert steps[0] > 100 and steps[-1] < 15 and rd >= RD_MIN


def test_draw_vs_equal_level_does_not_move():
    new, _, _ = glicko_step(1600, 80, 1600, 0.5)
    assert abs(new - 1600) < 1e-9


def test_black_win_counts_more_than_white_win():
    w, _, _ = glicko_step(1600, 80, 1600, 1, color="white")
    b, _, _ = glicko_step(1600, 80, 1600, 1, color="black")
    assert b > w > 1600


def test_surprising_streak_raises_volatility():
    r, rd, vol = 1600.0, 60.0, VOL_START
    v0 = vol
    for _ in range(6):  # you keep beating a "stronger" level: results surprise the system
        r_new, rd, vol = glicko_step(r, rd, r + 200, 1, vol)
        r = r_new
    assert vol >= v0


def test_rd_grows_with_time_away():
    assert _rd_now(50, 1.0, 1 + 60 * 86400) > _rd_now(50, 1.0, 1 + 86400)
