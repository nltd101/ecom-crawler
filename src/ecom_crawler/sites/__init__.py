from ecom_crawler.sites import lazada

# site name → module with:
#   new_session(data_dir, headless)        -> async context manager giving the browser page for a run
#   async unblock(data_dir)                -> visible browser to solve a captcha or log in by hand
#   async search(session, target, page_no) -> list[Product]   (target: models.Target)
SITES = {
    "lazada": lazada,
    # "shopee": shopee,  # off for now: needs a login, see sites/shopee.py
}
