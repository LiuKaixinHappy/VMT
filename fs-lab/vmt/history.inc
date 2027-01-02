    // Physical-only, single-core, trusted FS study. Requests still use the
    // ordinary gem5 prefetch queue, MSHRs, snooping and memory timing.
    static const unsigned slots=[]() -> unsigned {
        auto env=std::getenv("VMT_FETCH_SLOTS");
        return env ? std::atoi(env) : 0;
    }();
    if (slots) {
        static o3::FetchHistory history;
        history.observe(slots==1 ? 0 : o3::fetchContext(),slots,blkAddr,
            [&](Addr target){ addresses.emplace_back(target,0); });
        return;
    }
