# Source

The canonical source for `src/common` is an upstream shared CLI library. Do not mix in copies from elsewhere. `tests/test_prompt_copy_drift.py` checks that the copies still match it when `PSK_COMMON_UPSTREAM` points at the upstream `common/`.
