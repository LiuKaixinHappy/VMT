// SPDX-License-Identifier: BSD-3-Clause
`timescale 1ns/1ps
module shadow_tb #(parameter integer SLOTS = 2);
    reg clk = 0;
    reg [11:0] ctrl;
    reg [47:0] wr_pa, inv_pa, rd_pa;
    reg [127:0] wr_data, expected;
    reg exp_hit;
    wire hit;
    wire [127:0] data;
    reg [31:0] insn;
    reg el1;
    wire hint;
    integer fd, n, line, n_hits;
    reg [8191:0] path;

    context_save_hint dec(.a64_kernel(el1), .instruction(insn), .start_save(hint));
    context_shadow #(.SLOTS(SLOTS)) dut(
        .clk(clk), .reset(ctrl[11]), .flush(ctrl[10]), .inv_valid(ctrl[9]),
        .wr_valid(ctrl[8]), .wr_ok(ctrl[7]), .wr_first(ctrl[6]),
        .wr_thread(ctrl[5]), .wr_pair(ctrl[4]),
        .rd_valid(ctrl[3]), .rd_ok(ctrl[2]), .rd_thread(ctrl[1]), .rd_pair(ctrl[0]),
        .inv_pa(inv_pa), .wr_pa(wr_pa), .rd_pa(rd_pa), .wr_data(wr_data),
        .rd_hit(hit), .rd_data(data)
    );

    initial begin
        el1=1; insn=32'ha8815113; #1;
        if (hint !== 1'b1) $fatal(1,"expected save hint");
        el1=0; #1;
        if (hint !== 1'b0) $fatal(1,"EL0 must not allocate");
        el1=1; insn=32'ha8c15113; #1;
        if (hint !== 1'b0) $fatal(1,"load is not a save");
        insn=32'ha9005113; #1;
        if (hint !== 1'b0) $fatal(1,"the fixed-offset software variant is not the target");
        if (!$value$plusargs("vectors=%s",path)) $fatal(1,"missing +vectors");
        fd=$fopen(path,"r");
        if (!fd) $fatal(1,"cannot open vectors");
        line=0; n_hits=0;
        while (!$feof(fd)) begin
            n=$fscanf(fd,"%h %h %h %h %h %h %h\n",
                      ctrl,wr_pa,wr_data,inv_pa,rd_pa,exp_hit,expected);
            if (n==7) begin
                line=line+1;
                #2;
                if (hit !== exp_hit || data !== expected)
                    $fatal(1,"line %0d ctrl=%h PA=%h hit=%b expected=%b data=%h expected=%h",
                           line,ctrl,rd_pa,hit,exp_hit,data,expected);
                if (hit) n_hits=n_hits+1;
                #1; clk=1; #2; clk=0;
            end else if (n!=-1) $fatal(1,"malformed vector at %0d",line+1);
        end
        if (!line) $fatal(1,"empty vector file");
        $fclose(fd);
        $display("PASS %0d cycles, %0d successful reads, all data and miss outputs checked",line,n_hits);
        $finish;
    end
endmodule
