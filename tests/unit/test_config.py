def test_rythme_assoupli():
    from auchan_drive import config

    assert (config.MIN_DELAY, config.MAX_DELAY) == (0.8, 1.5)
