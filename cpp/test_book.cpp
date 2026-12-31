#include "order_book.hpp"

#include <cassert>
#include <cstdint>
#include <limits>
#include <optional>
#include <stdexcept>
#include <utility>
#include <vector>

using namespace mr;
using Depth = std::vector<std::pair<std::int64_t, std::int64_t>>;
constexpr auto buy = Side::Buy;
constexpr auto sell = Side::Sell;

template <class Error, class Action>
void expect_error(Action act) {
    try {
        act();
    } catch (const Error&) {
        return;
    }
    assert(false && "Expected an exception");
}

void fills(const std::vector<Trade>& actual, const std::vector<Trade>& expected) {
    assert(actual == expected);
}

template <bool Ordered>
void check_book() {
    OrderBook<Ordered> book;
    assert(!book.best_bid() && !book.best_ask() && !book.spread());
    fills(book.add_market_order(9, buy, 8), {});
    expect_error<std::invalid_argument>([&] { book.add_limit_order(9, buy, 10, 1); });

    // Integer and text IDs are distinct. A partially filled maker stays first.
    fills(book.add_limit_order(1, sell, 102, 4), {});
    fills(book.add_limit_order("1", sell, 101, 5), {});
    fills(book.add_limit_order(2, sell, 101, 3), {});
    fills(book.add_limit_order(3, buy, 99, 1), {});
    assert(book.spread() == 2);
    assert((book.depth(sell, 1) == Depth{{101, 8}}));
    expect_error<std::invalid_argument>([&] { book.depth(sell, 0); });
    expect_error<std::invalid_argument>([&] { book.add_market_order(1, buy, 20); });
    expect_error<std::invalid_argument>([&] { book.add_market_order(" \t", buy, 20); });
    expect_error<std::invalid_argument>([&] { book.add_limit_order(4, buy, 103, 0); });
    fills(book.add_limit_order(4, buy, 101, 2), {{"1", 4, 101, 2}});
    fills(book.add_market_order(5, buy, 10),
          {{"1", 5, 101, 3}, {2, 5, 101, 3}, {1, 5, 102, 4}});
    assert(!book.best_ask() && !book.spread());
    expect_error<std::out_of_range>([&] { book.cancel_order("1"); });
    expect_error<std::invalid_argument>([&] { book.add_market_order(4, sell, 1); });
    assert(book.cancel_order(3) == 1);
    expect_error<std::invalid_argument>([&] { book.add_market_order(3, buy, 1); });
    assert(!book.best_bid());

    // A failed crossing edit must preserve both the order and its queue position.
    book.add_limit_order(10, buy, 97, 6);
    book.add_limit_order(15, buy, 97, 1);
    book.add_limit_order(11, buy, 97, 5);
    book.add_limit_order(12, buy, 97, 3);
    book.add_limit_order(13, sell, 100, 2);
    assert(book.cancel_order(15) == 1);
    expect_error<std::invalid_argument>([&] { book.modify_order(10, 101, -1); });
    expect_error<std::invalid_argument>([&] { book.modify_order(11); });
    assert((book.depth(buy) == Depth{{97, 14}}));
    fills(book.modify_order(10, std::nullopt, 4), {});
    fills(book.modify_order(10, 97, 4), {});
    fills(book.modify_order(11, std::nullopt, 7), {});
    fills(book.add_market_order(14, sell, 9),
          {{10, 14, 97, 4}, {12, 14, 97, 3}, {11, 14, 97, 2}});
    fills(book.modify_order(11, 101), {{13, 11, 100, 2}});
    assert((book.depth(buy) == Depth{{101, 3}}));
    assert(book.cancel_order(11) == 3);
    expect_error<std::out_of_range>([&] { book.modify_order(11, 98); });

    // Repricing into a populated queue joins the back. Market excess expires.
    book.add_limit_order(20, sell, 105, 1);
    book.add_limit_order(21, sell, 104, 2);
    fills(book.modify_order(20, 104), {});
    fills(book.add_market_order(22, buy, 8), {{21, 22, 104, 2}, {20, 22, 104, 1}});
    assert(!book.best_bid() && !book.best_ask());

    // Aggregation cannot wrap, and a failed depth read leaves both orders live.
    constexpr auto max_size = std::numeric_limits<std::int64_t>::max();
    book.add_limit_order(30, buy, 90, max_size);
    book.add_limit_order(31, buy, 90, 1);
    expect_error<std::overflow_error>([&] { book.depth(buy); });
    assert(book.cancel_order(31) == 1);
    assert(book.cancel_order(30) == max_size);
    assert(book.depth(buy).empty());
}

int main() {
    check_book<true>();
    check_book<false>();
}
