from memoryd.redact import redact


def test_email_and_phone_are_masked_with_counts():
    r = redact("Send it to marco.ruiz@orbitpay.dev or call (415) 555-0134.")
    assert r.text == "Send it to [EMAIL] or call [PHONE]."
    assert r.counts == {"EMAIL": 1, "PHONE": 1}


def test_only_luhn_valid_cards_are_masked():
    assert redact("card 4242 4242 4242 4242").text == "card [CARD]"
    assert redact("order 1234 5678 9012 3456").text == "order 1234 5678 9012 3456"


def test_times_years_and_ids_are_not_phones():
    s = "Deploy at 2026-12-02 15:06:12, PR #318, port 5432, 12 passed in 1.84s"
    assert redact(s).text == s


def test_secret_prefixes_and_assignments():
    r = redact("STRIPE_WEBHOOK_SECRET=whsec_9f8e7d6c5b4a3f2e1d0c9b8a and token ghp_abcdefghijklmnopqrstuvwxyz123456")
    assert "whsec_" not in r.text and "ghp_" not in r.text
    assert r.text.startswith("STRIPE_WEBHOOK_SECRET=[API_KEY]")
    assert r.counts["API_KEY"] == 2


def test_database_url_value_is_masked_but_name_kept():
    r = redact("DATABASE_URL=postgres://app:hunter22@db:5432/orbit")
    assert r.text == "DATABASE_URL=[API_KEY]"


def test_types_filter_limits_what_is_masked():
    r = redact("mail a@b.co or (415) 555-0134", types=["EMAIL"])
    assert r.text == "mail [EMAIL] or (415) 555-0134"
