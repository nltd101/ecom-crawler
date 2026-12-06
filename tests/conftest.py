import pytest

from ecom_crawler.models import Product


def product(**kw) -> Product:
    base = dict(
        site="lazada",
        item_id="1",
        name="Nồi chiên Philips",
        url="https://x/1",
        price=600,
        original_price=1000,
        rating=4.8,
        sold=200,
        is_mall=True,
    )
    return Product(**{**base, **kw})


@pytest.fixture
def make_product():
    return product
