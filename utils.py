import math

class FakePagination:
    def __init__(self, items, page, per_page):
        self.page = page
        self.per_page = per_page
        self.total = len(items)
        self.pages = math.ceil(self.total / per_page) if self.total > 0 else 1
        self.has_prev = page > 1
        self.has_next = page < self.pages
        self.prev_num = page - 1 if self.has_prev else None
        self.next_num = page + 1 if self.has_next else None
        self.items = items[(page - 1) * per_page : page * per_page]
        self.iter_pages = lambda **kwargs: range(1, self.pages + 1)