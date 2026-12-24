open_checkpoint route.dcp
write_edif -force route.edf
set f [open chip_top_pins.xdc w]
foreach p [lsort [get_ports]] {
    set pin [get_property PACKAGE_PIN $p]
    if {$pin eq ""} continue
    puts $f "set_property PACKAGE_PIN $pin \[get_ports {$p}\]"
    set ios [get_property IOSTANDARD $p]
    if {$ios ne ""} { puts $f "set_property IOSTANDARD $ios \[get_ports {$p}\]" }
    foreach prop {DIFF_TERM SLEW DRIVE PULLUP PULLDOWN IN_TERM} {
        set v [get_property -quiet $prop $p]
        if {$v ne "" && $v ne "0" && $v ne "FALSE" && $v ne "NONE"} { puts $f "set_property $prop $v \[get_ports {$p}\]" }
    }
}
close $f
set f [open clocks.txt w]
foreach c [get_clocks] { puts $f "[get_property NAME $c]\t[get_property PERIOD $c]\t[get_property SOURCE_PINS $c]" }
close $f
