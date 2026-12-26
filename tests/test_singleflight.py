"""并发合并本身只管理在途计算，不改变调用结果的缓存策略。"""

import pytest

from backend.core.singleflight import singleflight


def test_singleflight_does_not_retain_values_or_share_function_state():
    @singleflight
    def first(*, version):
        return second(version=version)

    @singleflight
    def second(*, version):
        return object()

    assert first(version="baseline") is not first(version="baseline")


def test_recursive_same_key_fails_without_blocking_or_poisoning_retry():
    nested = True

    @singleflight
    def read(key):
        return read(key) if nested else key

    with pytest.raises(RuntimeError, match="递归"):
        read("same")
    nested = False
    assert read("same") == "same"
