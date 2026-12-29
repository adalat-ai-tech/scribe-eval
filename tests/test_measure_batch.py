"""Tests for the batch-evaluation pipeline."""

import json

import pytest

from scribe import compute_aggregate_metrics, compute_sample_errors, evaluate_records


@pytest.fixture
def sample_jsonl(tmp_path):
    """Write a tiny JSONL file with two datasets of two samples each."""
    records = [
        {
            "text": "the case is closed.",
            "pred_text": "the case is closed.",
            "source_dataset": "dataset-a",
        },
        {
            "text": "charged u/s 302 IPC",
            "pred_text": "charged u/s 303 IPC",
            "source_dataset": "dataset-a",
        },
        {
            "text": "amount paid was Rs. 10,500",
            "pred_text": "amount paid was Rs. 10,500",
            "source_dataset": "dataset-b",
        },
        {
            "text": "hearing on 22.05.2023",
            "pred_text": "hearing on 23.05.2023",
            "source_dataset": "dataset-b",
        },
    ]
    path = tmp_path / "predictions.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return path


def test_compute_sample_errors_returns_one_entry_per_record(sample_jsonl, legal_domain):
    results = compute_sample_errors(str(sample_jsonl), domain_config=legal_domain)
    assert len(results) == 4


def test_compute_sample_errors_writes_detailed_output(tmp_path, sample_jsonl, legal_domain):
    out = tmp_path / "detailed.jsonl"
    compute_sample_errors(str(sample_jsonl), output_file=str(out), domain_config=legal_domain)
    assert out.exists()
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    # Each line must be valid JSON. The detailed per-category breakdown
    # is nested under the "detailed_report" key.
    parsed = [json.loads(line) for line in lines]
    assert all("detailed_report" in p for p in parsed)
    assert all("LEXICAL" in p["detailed_report"] for p in parsed)


def test_aggregate_metrics_has_overall_and_by_group(sample_jsonl, legal_domain):
    results = compute_sample_errors(str(sample_jsonl), domain_config=legal_domain)
    agg = compute_aggregate_metrics(results)
    assert "overall" in agg
    assert "by_group" in agg
    assert set(agg["by_group"].keys()) == {"dataset-a", "dataset-b"}


def test_aggregate_overall_metrics_have_required_categories(sample_jsonl, legal_domain):
    results = compute_sample_errors(str(sample_jsonl), domain_config=legal_domain)
    agg = compute_aggregate_metrics(results)
    overall = agg["overall"]
    for cat in ("LEXICAL", "NUMERAL", "PUNCT", "LEGAL"):
        assert cat in overall
        assert "error_rate" in overall[cat]


def test_per_dataset_totals_reflect_per_dataset_records(sample_jsonl, legal_domain):
    """The dataset-a aggregate must reflect the two dataset-a samples,
    independent of dataset-b's samples."""
    results = compute_sample_errors(str(sample_jsonl), domain_config=legal_domain)
    agg = compute_aggregate_metrics(results)
    # dataset-a has one perfect sample and one with a numeral substitution
    # ("302" -> "303"). So its NUMERAL substitutions should be exactly 1.
    assert agg["by_group"]["dataset-a"]["NUMERAL"]["substitutions"] == 1
    # dataset-b has one perfect sample and one with a date substitution.
    # Its NUMERAL category should also report at least one error.
    assert agg["by_group"]["dataset-b"]["NUMERAL"]["substitutions"] >= 1


def test_print_evaluation_summary_without_domain_config(sample_jsonl, capsys):
    """print_evaluation_summary must work on a batch measured without
    any domain (regression: it raised KeyError on the domain label).
    No domain category in the data means no domain column at all."""
    from scribe import print_evaluation_summary

    results = compute_sample_errors(str(sample_jsonl), domain_config=None)
    agg = compute_aggregate_metrics(results)
    print_evaluation_summary(agg)
    out = capsys.readouterr().out
    assert "OVERALL" in out
    assert "dataset-a" in out
    assert "dataset-b" in out
    # No domain category in the data -> no domain column at all.
    assert "ER_DOMAIN" not in out
    assert "N/A" not in out


def test_field_name_overrides(tmp_path, legal_domain):
    """compute_sample_errors honours custom ref/hyp field names."""
    records = [
        {"reference": "hello", "hypothesis": "hello", "source_dataset": "x"},
    ]
    path = tmp_path / "custom.jsonl"
    path.write_text(json.dumps(records[0]) + "\n", encoding="utf-8")
    results = compute_sample_errors(
        str(path), ref_field="reference", hyp_field="hypothesis", domain_config=legal_domain
    )
    assert len(results) == 1


def test_custom_group_field_propagates_to_by_group(tmp_path):
    """A custom group_by field must still split by_group
    (regression: all groups collapsed into 'unknown')."""
    records = [
        {"text": "one two", "pred_text": "one two", "ds": "set-a"},
        {"text": "three four", "pred_text": "three four", "ds": "set-b"},
    ]
    path = tmp_path / "custom_ds.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")

    results = compute_sample_errors(str(path), group_by="ds")
    agg = compute_aggregate_metrics(results)
    assert set(agg["by_group"].keys()) == {"set-a", "set-b"}


def test_group_by_any_field():
    """Grouping is generic: any record field (here a speaker id) splits
    the aggregate, not only a dataset identifier."""
    records = [
        {"text": "one two", "pred_text": "one two", "speaker": "spk1"},
        {"text": "three four", "pred_text": "three for", "speaker": "spk2"},
        {"text": "five six", "pred_text": "five six", "speaker": "spk1"},
    ]
    agg = compute_aggregate_metrics(evaluate_records(records, group_by="speaker"))
    assert set(agg["by_group"]) == {"spk1", "spk2"}
    assert agg["by_group"]["spk1"]["LEXICAL"]["total"] == 4
    assert agg["by_group"]["spk2"]["LEXICAL"]["substitutions"] == 1


def test_result_carries_group_key_only():
    """The grouping value lands under the reserved 'group' key; no
    'source_dataset' key is injected into results that lack one."""
    records = [{"text": "a b", "pred_text": "a b", "speaker": "spk1"}]
    (result,) = evaluate_records(records, group_by="speaker")
    assert result["group"] == "spk1"
    assert "source_dataset" not in result


def test_aggregation_includes_domain_categories_from_data(tmp_path, legal_domain):
    """Aggregation counts every category present in the sample reports.
    A batch measured with the legal domain has its LEGAL error counted
    and its LEGAL tokens in the combined denominator (regression: the
    category was silently dropped, reporting 0 errors and deflating
    every other category's rate)."""
    records = [
        {"text": "charged u/s 302", "pred_text": "charged us 302"},
    ]
    path = tmp_path / "legal.jsonl"
    path.write_text(json.dumps(records[0]) + "\n", encoding="utf-8")

    results = compute_sample_errors(str(path), domain_config=legal_domain)
    overall = compute_aggregate_metrics(results)["overall"]

    # Ground truth: 3 ref tokens (charged/LEXICAL, u/s/LEGAL, 302/NUMERAL),
    # exactly one error — the LEGAL substitution u/s -> us.
    assert "LEGAL" in overall
    assert overall["LEGAL"]["substitutions"] == 1
    assert overall["LEGAL"]["combined_total"] == 3
    total_errors = sum(
        c["substitutions"] + c["insertions"] + c["deletions"] for c in overall.values()
    )
    assert total_errors == 1


def test_aggregate_error_rate_recomputed_from_summed_counts(tmp_path):
    """Aggregate rates must be recomputed from summed counts over the
    combined denominator — never averaged per-sample rates. Two samples,
    8 LEXICAL tokens total, exactly 1 substitution => WER 1/8."""
    records = [
        {"text": "one two three four", "pred_text": "one two three four"},
        {"text": "one two three four", "pred_text": "one two tree four"},
    ]
    path = tmp_path / "rates.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")

    agg = compute_aggregate_metrics(compute_sample_errors(str(path)))
    word = agg["overall"]["LEXICAL"]
    assert word["substitutions"] == 1
    assert word["total"] == 8
    assert word["combined_total"] == 8
    assert word["error_rate"] == 1 / 8


def test_sandhi_hits_summed_across_samples_and_datasets(tmp_path):
    """sandhi_hits must sum across samples in both overall and
    by_group aggregates (paper Fig. 2 pair has 2 hits per sample)."""
    ref = "ഇന്ന് അല്ലെങ്കിൽ നാളെയാകട്ടെ"
    hyp = "ഇന്നല്ലെങ്കിൽ നാളെ ആകട്ടെ"
    records = [
        {"text": ref, "pred_text": hyp, "source_dataset": "d1"},
        {"text": ref, "pred_text": hyp, "source_dataset": "d1"},
        {"text": ref, "pred_text": hyp, "source_dataset": "d2"},
    ]
    path = tmp_path / "sandhi.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    agg = compute_aggregate_metrics(compute_sample_errors(str(path)))
    assert agg["overall"]["LEXICAL"]["sandhi_hits"] == 6
    assert agg["by_group"]["d1"]["LEXICAL"]["sandhi_hits"] == 4
    assert agg["by_group"]["d2"]["LEXICAL"]["sandhi_hits"] == 2


def test_non_string_group_ids_do_not_break_aggregation(tmp_path):
    """A numeric or JSON-array group id must not crash aggregation
    with an unhashable-type TypeError (PR review issue); non-string ids
    are stringified for grouping."""
    records = [
        {"text": "one two", "pred_text": "one two", "ds": 7},
        {"text": "three four", "pred_text": "three four", "ds": ["a", "b"]},
        {"text": "five six", "pred_text": "five six", "ds": {"k": "v"}},
    ]
    path = tmp_path / "odd_ids.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")

    results = compute_sample_errors(str(path), group_by="ds")
    agg = compute_aggregate_metrics(results)
    keys = agg["by_group"].keys()
    assert all(isinstance(k, str) for k in keys)
    assert "7" in keys
    assert len(keys) == 3


def test_falsy_group_ids_are_real_values(tmp_path):
    """Falsy scalars like 0 or false are legitimate group ids and must
    not collapse into 'unknown' (PR review issue); only a missing, null,
    or empty field falls back to 'unknown'."""
    records = [
        {"text": "a b", "pred_text": "a b", "ds": 0},
        {"text": "c d", "pred_text": "c d", "ds": False},
        {"text": "e f", "pred_text": "e f", "ds": ""},
        {"text": "g h", "pred_text": "g h", "ds": None},
        {"text": "i j", "pred_text": "i j"},
    ]
    path = tmp_path / "falsy_ids.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")

    results = compute_sample_errors(str(path), group_by="ds")
    agg = compute_aggregate_metrics(results)
    assert set(agg["by_group"].keys()) == {"0", "False", "unknown"}


def test_evaluate_records_matches_file_pipeline(sample_jsonl, legal_domain):
    """The in-memory API and the JSONL file loader must produce
    identical results for the same records — compute_sample_errors is a
    thin wrapper over evaluate_records."""
    with sample_jsonl.open(encoding="utf-8") as f:
        records = [json.loads(line) for line in f]

    from_records = evaluate_records(records, domain_config=None)
    from_file = compute_sample_errors(str(sample_jsonl), domain_config=None)
    assert from_records == from_file


def test_evaluate_records_does_not_mutate_input_records():
    """Callers keep ownership of their dicts: results are copies, and
    the report/canonical keys are never written into the inputs."""
    records = [{"text": "one two", "pred_text": "one too"}]
    snapshot = [dict(r) for r in records]

    results = evaluate_records(records)

    assert records == snapshot
    assert "detailed_report" in results[0]
    assert "detailed_report" not in records[0]


def test_evaluate_records_accepts_a_generator():
    """Any iterable works, not just lists (e.g. streaming from a file
    or a training loop)."""
    gen = ({"text": t, "pred_text": t} for t in ("a b", "c d"))
    results = evaluate_records(gen)
    assert len(results) == 2
    assert all("detailed_report" in r for r in results)


def test_evaluate_records_canonicalizes_group_ids():
    """The same group-id rules as the file pipeline apply in memory:
    custom field name honoured, non-strings stringified, only
    missing/null/empty falls back to 'unknown'."""
    records = [
        {"text": "a b", "pred_text": "a b", "ds": 7},
        {"text": "c d", "pred_text": "c d", "ds": 0},
        {"text": "e f", "pred_text": "e f"},
    ]
    results = evaluate_records(records, group_by="ds")
    assert [r["group"] for r in results] == ["7", "0", "unknown"]


def test_group_by_none_puts_every_record_in_overall():
    records = [
        {"text": "a b", "pred_text": "a b", "source_dataset": "ds1"},
        {"text": "c d", "pred_text": "c x", "source_dataset": "ds2"},
    ]
    results = evaluate_records(records, group_by=None)
    assert [r["group"] for r in results] == ["overall", "overall"]
    assert set(compute_aggregate_metrics(results)["by_group"]) == {"overall"}


def test_group_field_absent_from_every_record_is_overall():
    """Nothing to split by is one 'overall' group, not one 'unknown' group;
    'unknown' is kept for records missing a field that others carry."""
    records = [
        {"text": "a b", "pred_text": "a b"},
        {"text": "c d", "pred_text": "c x"},
    ]
    assert [r["group"] for r in evaluate_records(records, group_by="speaker")] == [
        "overall",
        "overall",
    ]
    assert [r["group"] for r in evaluate_records(records, workers=2)] == ["overall", "overall"]


def test_group_field_empty_on_every_record_is_overall():
    """A field present but null or empty everywhere also leaves nothing
    to split by."""
    records = [
        {"text": "a b", "pred_text": "a b", "speaker": None},
        {"text": "c d", "pred_text": "c x", "speaker": ""},
    ]
    assert [r["group"] for r in evaluate_records(records, group_by="speaker")] == [
        "overall",
        "overall",
    ]


def test_supplied_unknown_label_is_kept():
    """A record value that is literally 'unknown' is a real group label and
    must not be relabelled 'overall' (PR review issue)."""
    records = [
        {"text": "a b", "pred_text": "a b", "speaker": "unknown"},
        {"text": "c d", "pred_text": "c x", "speaker": "unknown"},
    ]
    for workers in (None, 2):
        results = evaluate_records(records, group_by="speaker", workers=workers)
        assert [r["group"] for r in results] == ["unknown", "unknown"]
        assert set(compute_aggregate_metrics(results)["by_group"]) == {"unknown"}


def test_group_by_a_field_named_group():
    """A record field literally named 'group' is honoured, not replaced by
    the default source_dataset grouping (PR review issue)."""
    records = [
        {"text": "a b", "pred_text": "a b", "source_dataset": "ds1", "group": "speakerA"},
        {"text": "a b", "pred_text": "a c", "source_dataset": "ds1", "group": "speakerB"},
    ]
    results = evaluate_records(records, group_by="group")
    assert set(compute_aggregate_metrics(results)["by_group"]) == {"speakerA", "speakerB"}


def test_parallel_workers_match_sequential(sample_jsonl, legal_domain):
    """workers=2 must return exactly the sequential results, in input
    order, including error details."""
    with sample_jsonl.open(encoding="utf-8") as f:
        records = [json.loads(line) for line in f]

    sequential = evaluate_records(records, domain_config=legal_domain, collect_error_details=True)
    parallel = evaluate_records(
        records, domain_config=legal_domain, collect_error_details=True, workers=2
    )
    assert parallel == sequential


def _write_lines(tmp_path, lines):
    path = tmp_path / "input.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_malformed_jsonl_fails_with_file_and_line_number(tmp_path):
    """A line that is not valid JSON must fail fast, naming the file
    and the 1-based line number so the record can be found and fixed."""
    path = _write_lines(
        tmp_path,
        [
            json.dumps({"text": "a b", "pred_text": "a b"}),
            '{"text": "broken',
        ],
    )
    with pytest.raises(ValueError, match=r"line 2.*invalid JSON"):
        compute_sample_errors(str(path))


def test_blank_lines_are_not_records(tmp_path):
    """Blank lines (interior or trailing) are skipped silently — they
    are formatting, not data, and must not shift error line numbers."""
    path = _write_lines(
        tmp_path,
        [
            json.dumps({"text": "a b", "pred_text": "a b"}),
            "",
            json.dumps({"text": "c d", "pred_text": "c d"}),
            "   ",
        ],
    )
    results = compute_sample_errors(str(path))
    assert len(results) == 2


def test_missing_text_field_fails_with_line_number(tmp_path):
    """A record without the hypothesis field must fail fast with the
    line number and field name, not KeyError deep in evaluation."""
    path = _write_lines(
        tmp_path,
        [
            json.dumps({"text": "a b", "pred_text": "a b"}),
            json.dumps({"text": "c d"}),
        ],
    )
    with pytest.raises(ValueError, match=r"line 2.*'pred_text'"):
        compute_sample_errors(str(path))


def test_null_text_field_fails_instead_of_scoring_empty(tmp_path):
    """A null reference must raise, not silently score as empty text
    (regression: None flowed into the tokenizer, which treated it as an
    empty transcript and counted every hypothesis token as insertion)."""
    path = _write_lines(
        tmp_path,
        [json.dumps({"text": None, "pred_text": "a b"})],
    )
    with pytest.raises(ValueError, match=r"line 1.*'text'.*null"):
        compute_sample_errors(str(path))


def test_non_string_text_field_fails(tmp_path):
    """Numbers/objects in a text field are data errors, not text."""
    path = _write_lines(
        tmp_path,
        [json.dumps({"text": "a b", "pred_text": 42})],
    )
    with pytest.raises(ValueError, match=r"line 1.*'pred_text'.*int"):
        compute_sample_errors(str(path))


def test_skip_bad_records_warns_and_evaluates_the_rest(tmp_path):
    """With skip_bad_records=True every bad line/record is skipped with
    a warning naming its line, and the good records still evaluate."""
    path = _write_lines(
        tmp_path,
        [
            json.dumps({"text": "a b", "pred_text": "a b"}),
            "not json at all",
            json.dumps({"text": None, "pred_text": "x"}),
            json.dumps({"text": "c d", "pred_text": "c d"}),
        ],
    )
    with pytest.warns(UserWarning) as caught:
        results = compute_sample_errors(str(path), skip_bad_records=True)
    assert len(results) == 2
    messages = [str(w.message) for w in caught]
    assert any("line 2" in m for m in messages)
    assert any("line 3" in m for m in messages)


def test_evaluate_records_validation_names_the_record_number():
    """The in-memory API reports the 1-based record number."""
    records = [
        {"text": "a b", "pred_text": "a b"},
        {"text": "c d"},
    ]
    with pytest.raises(ValueError, match=r"Record 2.*'pred_text'"):
        evaluate_records(records)


def test_evaluate_records_skip_bad_records():
    """skip_bad_records=True on the in-memory API warns and continues."""
    records = [
        {"text": "a b", "pred_text": "a b"},
        {"text": "c d", "pred_text": None},
        "not a dict",
    ]
    with pytest.warns(UserWarning):
        results = evaluate_records(records, skip_bad_records=True)
    assert len(results) == 1


def test_sequential_evaluation_streams_the_iterable(monkeypatch):
    """Sequential evaluation must interleave with consumption: each
    record is evaluated before the next one is pulled from a generator
    (PR review issue: an up-front validation pass materialized the
    whole input first, doubling memory and breaking the Iterable
    contract)."""
    import scribe.measure_batch as mb

    evaluated = []
    real_rates = mb.token_error_rates

    def counting_rates(*args, **kwargs):
        evaluated.append(1)
        return real_rates(*args, **kwargs)

    monkeypatch.setattr(mb, "token_error_rates", counting_rates)

    evaluated_when_second_pulled = []

    def gen():
        yield {"text": "a b", "pred_text": "a b"}
        evaluated_when_second_pulled.append(len(evaluated))
        yield {"text": "c d", "pred_text": "c d"}

    results = evaluate_records(gen())
    assert len(results) == 2
    # The first record must already be evaluated by the time the
    # generator is asked for the second one.
    assert evaluated_when_second_pulled == [1]


def test_default_field_names_follow_nemo_convention():
    """The default reference/hypothesis fields are text/pred_text (the
    NeMo manifest convention) — records using them evaluate without any
    field-name arguments."""
    records = [{"text": "one two", "pred_text": "one too"}]
    results = evaluate_records(records)
    assert results[0]["detailed_report"]["LEXICAL"]["substitutions"] == 1


def test_batch_reports_match_direct_text_error_rates(sample_jsonl, legal_domain):
    """_evaluate_one runs the pipeline stages itself (to share one
    tokenization across metrics); its per-sample reports must stay
    identical to direct text_error_rates calls."""
    from scribe import text_error_rates

    results = compute_sample_errors(str(sample_jsonl), domain_config=legal_domain)
    with sample_jsonl.open(encoding="utf-8") as f:
        records = [json.loads(line) for line in f]

    for rec, res in zip(records, results):
        direct = text_error_rates(rec["text"], rec["pred_text"], legal_domain)
        assert res["detailed_report"] == direct


def test_cer_block_present_and_micro_averaged():
    """Each result carries a reserved cer block; aggregates sum char
    counts and divide once (micro-average), never averaging rates.

    Hand-computed: s1 'ab cd'->'ab cd' (0 errors / 5 chars),
    s2 'ab'->'ax' (1 error / 2 chars) => overall CER 1/7, not the
    rate-average (0 + 0.5)/2."""
    records = [
        {"text": "ab cd", "pred_text": "ab cd", "source_dataset": "d1"},
        {"text": "ab", "pred_text": "ax", "source_dataset": "d2"},
    ]
    results = evaluate_records(records)
    assert results[0]["cer_scribe"]["char_errors"] == 0
    assert results[1]["cer_scribe"]["char_errors"] == 1

    agg = compute_aggregate_metrics(results)
    cer = agg["cer_scribe"]
    assert cer["overall"]["char_errors"] == 1
    assert cer["overall"]["ref_chars"] == 7
    assert cer["overall"]["cer_scribe"] == pytest.approx(1 / 7)
    assert cer["by_group"]["d2"]["cer_scribe"] == pytest.approx(1 / 2)


def test_aggregates_without_cer_blocks_omit_the_key():
    """Results built without cer blocks (older shape, hand-assembled
    aggregates) do not produce a cer entry — reporting then omits the
    CER column."""
    from scribe import text_error_rates

    report = text_error_rates("a b", "a b", None)
    agg = compute_aggregate_metrics([{"detailed_report": report, "group": "x"}])
    assert "cer_scribe" not in agg


def test_utf8_bom_jsonl_is_read_transparently(tmp_path):
    """A JSONL file saved with a UTF-8 BOM (Excel, Notepad) must load.

    The BOM is invisible in an editor but `json.loads` rejects it, so a
    BOM-prefixed first line used to abort the whole run with a confusing
    "Unexpected UTF-8 BOM" error instead of evaluating the file.
    """
    path = tmp_path / "bom.jsonl"
    path.write_text(
        '{"text": "the case is closed.", "pred_text": "the case is closed."}\n',
        encoding="utf-8-sig",
    )
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")

    results = compute_sample_errors(str(path))
    assert len(results) == 1
    assert results[0]["detailed_report"]["LEXICAL"]["error_rate"] == 0.0
