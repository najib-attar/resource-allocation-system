// Synthetic benchmark only. Keep the checked protocol executable separate.
#include <chrono>
#ifdef _WIN32
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <psapi.h>
#else
#include <sys/resource.h>
#endif

#define CDMCS_COLLECT_TIMING
#define main cdmcs_original_entry
#include "../i1/src/cdmcs_i1.cpp"
#undef main

static std::int64_t peak_resident_bytes() {
#ifdef _WIN32
    PROCESS_MEMORY_COUNTERS values{};
    if (GetProcessMemoryInfo(GetCurrentProcess(), &values, sizeof(values))) {
        return static_cast<std::int64_t>(values.PeakWorkingSetSize);
    }
#else
    rusage values{};
    if (getrusage(RUSAGE_SELF, &values) == 0) {
#ifdef __APPLE__
        return values.ru_maxrss;
#else
        return static_cast<std::int64_t>(values.ru_maxrss) * 1024;
#endif
    }
#endif
    return -1;
}

static std::string read_bounded_fixture() {
    std::string input;
    std::array<char, 65536> chunk{};
    while (std::cin) {
        std::cin.read(chunk.data(), static_cast<std::streamsize>(chunk.size()));
        const auto bytes = static_cast<std::size_t>(std::cin.gcount());
        require(bytes <= 16 * 1024 * 1024 - input.size(), "synthetic input exceeds limit");
        input.append(chunk.data(), bytes);
    }
    require(!std::cin.bad() && !input.empty(), "could not read the synthetic input");
    return input;
}

int main(int argc, char** argv) {
    try {
        const auto entered = TimingClock::now();
        require(argc >= 2, "expected work, transport, or startup");
        const std::string mode = argv[1];
#ifdef _WIN32
        require(_setmode(_fileno(stdin), _O_BINARY) != -1 && _setmode(_fileno(stdout), _O_BINARY) != -1,
                "could not configure binary streams");
#endif
        j::object statistics;
        if (mode != "startup") {
            const auto input = read_bounded_fixture();
            const auto received = TimingClock::now();
            std::string output;
            if (mode == "work") {
                boost::system::error_code error;
                auto document = j::parse(input, error);
                require(!error, "malformed timing fixture");
                auto instance = read_case(document);
                const auto prepared = TimingClock::now();
                auto result = solve(instance);
                const auto solved = TimingClock::now();
                output = j::serialize(result) + "\n";
                statistics["parse_validate_ns"] = timing_ns(received, prepared);
                statistics["index_ns"] = kernel_timing.index_ns;
                statistics["search_ns"] = kernel_timing.search_ns;
                statistics["response_dom_ns"] = kernel_timing.response_ns;
                statistics["solve_function_ns"] = timing_ns(prepared, solved);
                statistics["serialize_ns"] = timing_ns(solved, TimingClock::now());
            } else {
                require(mode == "transport" && argc == 3, "invalid timing mode");
                const auto bytes = std::stoul(argv[2]);
                require(bytes <= 16 * 1024 * 1024, "transport response exceeds limit");
                output.assign(bytes, 'x');
            }
            const auto prepared_output = TimingClock::now();
            std::cout.write(output.data(), static_cast<std::streamsize>(output.size()));
            std::cout.flush();
            statistics["input_read_ns"] = timing_ns(entered, received);
            statistics["output_write_ns"] = timing_ns(prepared_output, TimingClock::now());
        }
        statistics["child_work_ns"] = timing_ns(entered, TimingClock::now());
        statistics["peak_rss_bytes"] = peak_resident_bytes();
        std::cerr << j::serialize(statistics) << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "benchmark rejected: " << error.what() << '\n';
        return 2;
    }
}
