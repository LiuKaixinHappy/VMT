// SPDX-License-Identifier: BSD-3-Clause
// Decode hint only. Carry start_save on the first data beat of this store.
// A hint cannot grant access, make a store visible or substitute for a load.
module context_save_hint (
    input  wire        a64_kernel,
    input  wire [31:0] instruction,
    output wire        start_save
);
    // Linux v6.12 arm64 cpu_switch_to: stp x19, x20, [x8], #16
    assign start_save = a64_kernel && instruction == 32'ha8815113;
endmodule

// Reference RTL for a clean, L1D-inclusive shadow of stores to kernel memory.
// Physically tagged. Two entries per hardware thread by default. No ISA state.
// Integrator supplies qualified, serialized events as specified in README.md.
module context_shadow #(
    parameter integer SLOTS = 2 // synthesis-time comparison: 1, 2 or 4 per thread
) (
    input  wire         clk,
    input  wire         reset,       // synchronous reset, excludes combinational hits
    input  wire         flush,       // domain change / lost inclusion / event overflow

    // Each visible store must be observed, including stores that cannot fill.
    // wr_ok permits capture only for an eligible resident kernel store.
    input  wire         wr_valid,
    input  wire         wr_ok,
    input  wire         wr_first,    // decode hint, valid only on first word/pair
    input  wire         wr_thread,
    input  wire         wr_pair,     // 1: two 64-bit words, 0: one word
    input  wire [47:0]  wr_pa,
    input  wire [127:0] wr_data,     // lower-address word in [63:0]

    // Other writers, eviction, loss of read permission or coherence events.
    input  wire         inv_valid,
    input  wire [47:0]  inv_pa,      // one physical cache line

    // rd_ok includes original permissions, memory ordering and LSQ checks.
    input  wire         rd_valid,
    input  wire         rd_ok,
    input  wire         rd_thread,
    input  wire         rd_pair,
    input  wire [47:0]  rd_pa,
    output wire         rd_hit,      // on a miss, ignore rd_data and use normal path
    output wire [127:0] rd_data
);
    localparam integer WORDS = 13;
    localparam integer BANKS = 2 * SLOTS;
    localparam integer SW = SLOTS <= 1 ? 1 : $clog2(SLOTS);
    generate
        if (SLOTS != 1 && SLOTS != 2 && SLOTS != 4) begin : invalid_size
            initial $fatal(1, "SLOTS must be 1, 2 or 4");
        end
    endgenerate
    // used=0 invalid, 1..12 an incomplete prefix, 13 a readable image.
    reg [44:0] tag [0:BANKS-1]; // PA[47:3], restricted to one 4 KiB granule
    reg [3:0] used [0:BANKS-1];
    reg [SW-1:0] victim [0:1];   // next slot in rotation, one selector per thread

    function automatic touches_line(input [44:0] base, input [47:0] pa);
        reg [8:0] last_word;
        begin
            last_word = base[8:0] + 9'd12;
            touches_line = (base[44:9] == pa[47:12]) &&
                           (pa[11:6] >= base[8:3]) && (pa[11:6] <= last_word[8:3]);
        end
    endfunction

    function automatic single_line(input [47:0] pa, input pair_access);
        single_line = (pa[2:0] == 0) && !(pair_access && pa[5:3] == 3'd7);
    endfunction

    wire drop_all = reset || flush || (wr_valid &&
                    (inv_valid || !single_line(wr_pa, wr_pair)));
    wire begin_save = wr_valid && wr_ok && wr_first &&
                      (wr_pa[11:0] <= 12'd3992) && !drop_all;
    // The first beat will invalidate any copy touching its line. Reuse an
    // incomplete or invalidated bank before evicting an unrelated snapshot.
    // This also covers a refresh at exactly the same base.
    wire [BANKS-1:0] recycled;
    wire [SLOTS-1:0] free_slots = wr_thread ? recycled[BANKS-1:SLOTS]
                                           : recycled[SLOTS-1:0];
    reg [SW-1:0] chosen;
    integer s;
    always @* begin
        chosen = victim[wr_thread];
        for (s = SLOTS-1; s >= 0; s = s - 1)
            if (free_slots[s]) chosen = s[SW-1:0];
    end

    always @(posedge clk) begin
        if (drop_all) begin
            victim[0] <= 0;
            victim[1] <= 0;
        end else if (begin_save)
            victim[wr_thread] <= (SLOTS == 1) ? 0 : chosen + 1'b1;
    end

    // Route the two input words once per core, before the per-word enables.
    // All partial continuations for a thread use the same sequential pointer.
    wire [BANKS-1:0] append_odd;
    wire starts_odd = |append_odd;
    wire [63:0] even_data = (wr_pair &&  starts_odd) ? wr_data[127:64] : wr_data[63:0];
    wire [63:0] odd_data  = (wr_pair && !starts_odd) ? wr_data[127:64] : wr_data[63:0];
    wire [BANKS-1:0] match;
    wire [BANKS-1:0] sole;
    wire [BANKS-1:0] read_odd;
    wire [127:0] response [0:BANKS-1];
    genvar i, j;
    generate
        for (i = 0; i < BANKS; i = i + 1) begin : bank
            localparam THREAD = (i >= SLOTS);
            localparam [BANKS-1:0] SELF = 1 << i;
            reg [831:0] words;
            wire partial = (used[i] != 0) && (used[i] < WORDS);
            wire first = begin_save && (wr_thread == THREAD) && (chosen == i % SLOTS);
            wire step = wr_valid && wr_ok && !wr_first && (wr_thread == THREAD)
                      && partial && (tag[i][44:9] == wr_pa[47:12])
                      && (wr_pa[11:3] == tag[i][8:0] + {5'b0, used[i]})
                      && (!wr_pair || used[i] <= 11);
            assign append_odd[i] = step && used[i][0];
            wire wr_conflict = wr_valid && touches_line(tag[i], wr_pa);
            assign recycled[i] = used[i] < WORDS || wr_conflict;
            wire inv_conflict = inv_valid && touches_line(tag[i], inv_pa);
            wire cancel = wr_conflict || inv_conflict ||
                          (begin_save && wr_thread == THREAD && partial);

            // Only ordered, complete words can extend an image. Never revive
            // an invalidated prefix by accepting a trailing response.
            always @(posedge clk) begin
                if (drop_all)
                    used[i] <= 0;
                else if (first) begin
                    tag[i] <= wr_pa[47:3];
                    used[i] <= wr_pair ? 4'd2 : 4'd1;
                end else if (step)
                    used[i] <= used[i] + (wr_pair ? 4'd2 : 4'd1);
                else if (cancel)
                    used[i] <= 0;
            end

            // No bulk copy out of the physical register file. Tap an existing
            // store beat. Data in an invalid bank can never drive rd_data.
            wire [3:0] first_word = first ? 4'd0 : used[i];
            for (j = 0; j < WORDS; j = j + 1) begin : word
                always @(posedge clk) begin
                    if (!drop_all && (first || step) &&
                        (first_word == j || (wr_pair && first_word + 1 == j)))
                        words[64*j +: 64] <= (j % 2 == 0) ? even_data : odd_data;
                end
            end

            // Suppress a stale read on the *same* beat as any conflicting
            // write or invalidation. An independent read can use the old bank.
            wire [8:0] index = rd_pa[11:3] - tag[i][8:0];
            assign match[i] = !drop_all && rd_valid && rd_ok &&
                (rd_thread == THREAD) && single_line(rd_pa, rd_pair) &&
                used[i] == WORDS && !wr_conflict && !inv_conflict &&
                rd_pa[47:12] == tag[i][44:9] && rd_pa[11:3] >= tag[i][8:0] &&
                (rd_pair ? (!index[0] && index <= 10) : index <= 12);
            wire [895:0] padded = {64'b0, words};
            // The six LDPs begin at relative words 0, 2, ..., 10.
            // An odd-position pair falls back. Singles can use either half.
            wire [127:0] pair_data = padded[{index[3:1], 7'b0} +: 128];
            assign response[i] = match[i] ? pair_data : 128'b0;
            assign read_odd[i] = match[i] && index[0];
            assign sole[i] = match == SELF;
        end
    endgenerate

    // Fail closed if an unexpected duplicate tag ever occurs.
    assign rd_hit = |sole;
    reg [127:0] selected;
    integer k;
    always @* begin
        selected = 128'b0;
        for (k = 0; k < BANKS; k = k + 1)
            selected = selected | response[k];
    end
    wire [63:0] single_data = (|read_odd) ? selected[127:64] : selected[63:0];
    assign rd_data = rd_hit ? (rd_pair ? selected : {64'b0, single_data}) : 128'b0;
endmodule
