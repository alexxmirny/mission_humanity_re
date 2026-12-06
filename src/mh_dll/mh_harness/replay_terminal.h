#pragma once

#include <cstdint>

namespace mh::harness_terminal {

// One recorded prefix, observed only through HASH and the existing scoped body calls.
// No allocation, game-memory access, clock production or file I/O lives here.
struct tracker {
    uint32_t    expected = 0, entered = 0, completed = 0, clocks = 0, inflight = 0;
    uint64_t    hash_clock = 0;
    const char *failure    = nullptr;
    bool        hold = false, queued = false;
    long        ticket = 0;

    bool enabled() const { return expected != 0; }
    void arm(uint32_t count) {
        *this    = {};
        expected = count;
    }
    void refuse(const char *reason) {
        if (enabled() && !failure) failure = reason;
    }
    void observe_clock(uint32_t step, uint64_t observed, bool available, uint64_t recorded) {
        if (!enabled()) return;
        if (step != clocks + 1 || step > expected) {
            refuse("clock-axis");
            return;
        }
        ++clocks;
        hash_clock = observed;
        if (!available || observed != recorded) refuse("clock-mismatch");
    }
    void enter(uint32_t step) {
        if (!enabled()) return;
        if (hold || inflight || step != entered + 1 || step != completed + 1 ||
            step != clocks || step > expected) {
            refuse("body-entry-axis");
            return;
        }
        entered  = step;
        inflight = step;
    }
    void leave(uint32_t step) {
        if (!enabled()) return;
        if (!inflight || inflight != step || step != completed + 1) {
            refuse("body-return-axis");
        } else {
            completed = step;
            inflight  = 0;
        }
        // Even failed evidence must not execute an unrecorded tail after the target body.
        if (step >= expected) hold = true;
    }
    bool complete(uint32_t step, uint32_t hashes, uint32_t entries) const {
        return enabled() && !failure && hold && !inflight && step == expected &&
               entered == expected && completed == expected && clocks == expected &&
               hashes == expected && entries == expected;
    }
    void published(long position) {
        queued = true;
        ticket = position;
    }
    bool may_exit(bool ticket_done) const {
        return !enabled() || (queued && !failure && hold && ticket_done);
    }
};

} // namespace mh::harness_terminal
