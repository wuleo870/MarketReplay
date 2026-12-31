#pragma once

#include <algorithm>
#include <cstdint>
#include <iterator>
#include <limits>
#include <list>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <type_traits>
#include <unordered_map>
#include <utility>
#include <variant>
#include <vector>

namespace mr {

using Int = std::int64_t;
using Id = std::variant<Int, std::string>;
enum class Side { Buy, Sell };

struct Trade {
    Id maker_id;
    Id taker_id;
    Int price;
    Int quantity;

    bool operator==(const Trade& other) const {
        return maker_id == other.maker_id && taker_id == other.taker_id &&
               price == other.price && quantity == other.quantity;
    }
};

// The two engines differ only in their price index and how they find its best key.
template<bool Ordered = true>
class OrderBook {
    struct Maker {
        Id id;
        Int remaining;
    };
    using Queue = std::list<Maker>;
    using Levels = std::conditional_t<Ordered, std::map<Int, Queue>,
                                              std::unordered_map<Int, Queue>>;
    struct Location {
        Side side;
        Int price;
        typename Queue::iterator order;
    };

    Levels bids_, asks_;
    // A missing key is unused. A key with no location is a retired ID.
    std::unordered_map<Id, std::optional<Location>> ids_;

    static void check_id(const Id& id) {
        const auto* text = std::get_if<std::string>(&id);
        if (text && text->find_first_not_of(" \t\r\n\f\v") == std::string::npos)
            throw std::invalid_argument("blank order ID");
    }

    static void check_side(Side side) {
        if (side != Side::Buy && side != Side::Sell)
            throw std::invalid_argument("invalid side");
    }

    static void positive(Int value) {
        if (value <= 0) throw std::invalid_argument("expected a positive integer");
    }

    void accept(const Id& id, Side side, Int quantity) {
        check_id(id);
        check_side(side);
        positive(quantity);
        if (!ids_.try_emplace(id, std::nullopt).second)
            throw std::invalid_argument("duplicate order ID");
    }

    Location locate(const Id& id) const {
        check_id(id);
        auto found = ids_.find(id);
        if (found == ids_.end() || !found->second)
            throw std::out_of_range("order is not resting");
        return *found->second;
    }

    template<class Index>
    static auto best(Index& levels, Side side) {
        if (levels.empty()) return levels.end();
        if constexpr (Ordered) {
            return side == Side::Buy ? std::prev(levels.end()) : levels.begin();
        } else {
            return std::min_element(levels.begin(), levels.end(),
                [side](const auto& a, const auto& b) {
                    return side == Side::Buy ? a.first > b.first : a.first < b.first;
                });
        }
    }

    void remove(const Id& id, const Location& at) {
        auto& levels = at.side == Side::Buy ? bids_ : asks_;
        auto level = levels.find(at.price);
        ids_.at(id).reset();
        level->second.erase(at.order);
        if (level->second.empty()) levels.erase(level);
    }

    std::vector<Trade> execute(const Id& id, Side side, std::optional<Int> limit, Int left) {
        const bool buying = side == Side::Buy;
        auto& opposite = buying ? asks_ : bids_;
        std::vector<Trade> trades;
        while (left > 0 && !opposite.empty()) {
            auto level = best(opposite, buying ? Side::Sell : Side::Buy);
            const Int price = level->first;
            if (limit && (buying ? price > *limit : price < *limit)) break;

            auto& queue = level->second;
            while (left > 0 && !queue.empty()) {
                auto& maker = queue.front();
                const Int filled = std::min(left, maker.remaining);
                trades.push_back({maker.id, id, price, filled});
                left -= filled;
                maker.remaining -= filled;
                if (!maker.remaining) {
                    ids_.at(maker.id).reset();
                    queue.pop_front();
                }
            }
            if (queue.empty()) opposite.erase(level);
        }
        if (left > 0 && limit) {
            auto& queue = (buying ? bids_ : asks_)[*limit];
            queue.push_back({id, left});
            ids_.at(id) = Location{side, *limit, std::prev(queue.end())};
        }
        return trades;
    }

public:
    OrderBook() = default;
    // Copied iterators would still point into the original book.
    OrderBook(const OrderBook&) = delete;
    OrderBook& operator=(const OrderBook&) = delete;

    std::vector<Trade> add_limit_order(const Id& id, Side side, Int price, Int quantity) {
        positive(price);
        accept(id, side, quantity);
        return execute(id, side, price, quantity);
    }

    std::vector<Trade> add_market_order(const Id& id, Side side, Int quantity) {
        accept(id, side, quantity);
        return execute(id, side, std::nullopt, quantity);
    }

    Int cancel_order(const Id& id) {
        const auto at = locate(id);
        const Int remaining = at.order->remaining;
        remove(id, at);
        return remaining;
    }

    std::vector<Trade> modify_order(const Id& id, std::optional<Int> price = std::nullopt,
                                  std::optional<Int> quantity = std::nullopt) {
        const auto at = locate(id);
        if (!price && !quantity) throw std::invalid_argument("empty modification");
        const Int next_price = price.value_or(at.price);
        const Int next_size = quantity.value_or(at.order->remaining);
        positive(next_price);
        positive(next_size);
        if (next_price == at.price && next_size <= at.order->remaining) {
            at.order->remaining = next_size;
            return {};
        }
        remove(id, at);
        return execute(id, at.side, next_price, next_size);
    }

    std::optional<Int> best_bid() const {
        if (bids_.empty()) return std::nullopt;
        return best(bids_, Side::Buy)->first;
    }

    std::optional<Int> best_ask() const {
        if (asks_.empty()) return std::nullopt;
        return best(asks_, Side::Sell)->first;
    }

    std::optional<Int> spread() const {
        const auto bid = best_bid(), ask = best_ask();
        if (!bid || !ask) return std::nullopt;
        return *ask - *bid;
    }

    std::vector<std::pair<Int, Int>> depth(Side side, std::optional<Int> count = std::nullopt) const {
        check_side(side);
        if (count) positive(*count);
        const auto& levels = side == Side::Buy ? bids_ : asks_;
        std::vector<Int> prices;
        for (const auto& level : levels) prices.push_back(level.first);
        if constexpr (!Ordered) std::sort(prices.begin(), prices.end());
        if (side == Side::Buy) std::reverse(prices.begin(), prices.end());
        if (count && static_cast<std::size_t>(*count) < prices.size())
            prices.resize(static_cast<std::size_t>(*count));

        std::vector<std::pair<Int, Int>> result;
        for (Int price : prices) {
            Int total = 0;
            for (const auto& maker : levels.at(price)) {
                if (maker.remaining > std::numeric_limits<Int>::max() - total)
                    throw std::overflow_error("depth exceeds int64 range");
                total += maker.remaining;
            }
            result.emplace_back(price, total);
        }
        return result;
    }
};

} // namespace mr
