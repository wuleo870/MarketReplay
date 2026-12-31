// A small command-line adapter for the six-column, integer-ID benchmark traces.
#include "order_book.hpp"

#include <array>
#include <charconv>
#include <chrono>
#include <fstream>
#include <iostream>
#include <string_view>

namespace {
using namespace mr;
using Clock = std::chrono::steady_clock;
using Ns = std::chrono::nanoseconds;

enum class Kind { Limit, Market, Cancel, Modify };
struct Event {
    Kind kind;
    Id id;
    Side side;
    std::optional<Int> price;
    std::optional<Int> quantity;
};
struct Trace {
    std::vector<Event> setup, timed;
};
struct Outcome {
    std::vector<Trade> trades;
    Int cancelled = 0;
};

Int integer(std::string_view s) {
    Int value;
    const auto end = s.data() + s.size();
    const auto result = std::from_chars(s.data(), end, value);
    if (result.ec != std::errc{} || result.ptr != end)
        throw std::runtime_error("expected a signed 64-bit integer");
    return value;
}

std::array<std::string_view, 6> fields(std::string_view line) {
    std::array<std::string_view, 6> parts;
    for (std::size_t i = 0; i < parts.size(); ++i) {
        auto comma = line.find(',');
        if ((comma == line.npos) != (i == parts.size() - 1))
            throw std::runtime_error("trace must have six columns");
        parts[i] = line.substr(0, comma);
        if (comma != line.npos) line.remove_prefix(comma + 1);
    }
    return parts;
}

Trace load(const char* path) {
    std::ifstream file(path);
    std::string line;
    if (!std::getline(file, line) || line != "stage,kind,order_id,side,price,quantity")
        throw std::runtime_error("missing file or unsupported trace header");
    Trace trace;
    while (std::getline(file, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        auto [stage, kind, id, side, price, qty] = fields(line);
        Event event{Kind::Limit, integer(id), Side::Buy, std::nullopt, std::nullopt};
        if (kind == "market") event.kind = Kind::Market;
        else if (kind == "cancel") event.kind = Kind::Cancel;
        else if (kind == "modify") event.kind = Kind::Modify;
        else if (kind != "limit") throw std::runtime_error("unrecognized operation");

        if (kind == "limit" || kind == "market") {
            if (side == "sell") event.side = Side::Sell;
            else if (side != "buy") throw std::runtime_error("unknown side");
            if (qty.empty() || (kind == "limit" && price.empty()))
                throw std::runtime_error("incomplete submission");
        } else if (!side.empty()) throw std::runtime_error("unexpected side");
        if ((kind == "market" && !price.empty()) ||
            (kind == "cancel" && (!price.empty() || !qty.empty())))
            throw std::runtime_error("unexpected price or size");
        if (!price.empty()) event.price = integer(price);
        if (!qty.empty()) event.quantity = integer(qty);
        if (stage == "setup" && trace.timed.empty()) trace.setup.push_back(event);
        else if (stage == "timed") trace.timed.push_back(event);
        else throw std::runtime_error("invalid stage or setup after timing");
    }
    if (!file.eof() || trace.timed.empty()) throw std::runtime_error("bad or empty trace");
    return trace;
}

template<class Book>
Outcome dispatch(Book& book, const Event& e) {
    switch (e.kind) {
    case Kind::Limit: return {book.add_limit_order(e.id, e.side, *e.price, *e.quantity)};
    case Kind::Market: return {book.add_market_order(e.id, e.side, *e.quantity)};
    case Kind::Modify: return {book.modify_order(e.id, e.price, e.quantity)};
    case Kind::Cancel: return {{}, book.cancel_order(e.id)};
    }
    throw std::logic_error("unknown kind");
}

template<class Book>
void print_depth(const Book& book) {
    for (Side side : {Side::Buy, Side::Sell}) {
        std::cout << (side == Side::Buy ? "buy" : "sell");
        for (auto [price, size] : book.depth(side)) std::cout << ' ' << price << ':' << size;
        std::cout << '\n';
    }
}

// Emit a record even for submissions with no trades. A zero quote means absent.
template<class Book>
void verify(const Trace& trace) {
    Book book;
    for (const auto* block : {&trace.setup, &trace.timed}) {
        for (const auto& e : *block) {
            try {
                const auto out = dispatch(book, e);
                if (out.cancelled) std::cout << "cancel " << out.cancelled;
                else std::cout << "fills";
                for (const Trade& t : out.trades)
                    std::cout << ' ' << std::get<Int>(t.maker_id) << ':' << std::get<Int>(t.taker_id)
                              << ':' << t.price << ':' << t.quantity;
            } catch (const std::invalid_argument&) {
                std::cout << "invalid";
            } catch (const std::out_of_range&) {
                std::cout << "inactive";
            }
            std::cout << " | " << book.best_bid().value_or(0) << ' '
                      << book.best_ask().value_or(0) << '\n';
        }
    }
    print_depth(book);
}

template<class Book>
void benchmark(const Trace& trace, bool latency_first) {
    {
        Book warm;
        for (const auto& e : trace.setup) dispatch(warm, e);
        for (std::size_t i = 0; i < std::min<std::size_t>(2000, trace.timed.size()); ++i)
            dispatch(warm, trace.timed[i]);
    }
    std::vector<Int> samples;
    samples.reserve(trace.timed.size());
    Int elapsed = 0;
    for (bool latency : {latency_first, !latency_first}) {
        Book book;
        for (const auto& e : trace.setup) dispatch(book, e);
        if (latency) {
            for (const auto& e : trace.timed) {
                auto start = Clock::now();
                dispatch(book, e);
                samples.push_back(std::chrono::duration_cast<Ns>(Clock::now() - start).count());
            }
        } else {
            auto start = Clock::now();
            for (const auto& e : trace.timed) dispatch(book, e);
            elapsed = std::chrono::duration_cast<Ns>(Clock::now() - start).count();
        }
        print_depth(book);
    }
    // Python uses exactly the same quantile function for all three engines.
    std::cout << elapsed << '\n';
    for (Int value : samples) std::cout << value << ' ';
    std::cout << '\n';
}

template<class Book>
void run(std::string_view mode, const Trace& trace) {
    if (mode == "verify") verify<Book>(trace);
    else if (mode == "bulk-first" || mode == "latency-first")
        benchmark<Book>(trace, mode == "latency-first");
    else throw std::runtime_error("unknown mode");
}
} // namespace

int main(int argc, char** argv) {
    std::ios::sync_with_stdio(false);
    try {
        if (argc != 4) throw std::runtime_error("usage: replay MODE cpp_map|cpp_scan TRACE.csv");
        std::string_view engine = argv[2];
        auto trace = load(argv[3]);
        if (engine == "cpp_map") run<mr::OrderBook<true>>(argv[1], trace);
        else if (engine == "cpp_scan") run<mr::OrderBook<false>>(argv[1], trace);
        else throw std::runtime_error("unknown engine");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
