# Inbound filter, written in the style of a Cloverleaf TPS (Tcl proc).
#
# The engine calls filter_message once per inbound message with the raw HL7
# text, before routing. It must return a disposition:
#   CONTINUE  process the message normally
#   KILL      drop it (the sender still gets AA; the drop is logged)
#
# Rule: drop messages for test patients (last name ZZTEST). Source systems
# sometimes send test registrations to production; they must not reach the EHR.

proc filter_message {msg} {
    # HL7 separates segments with \r; files saved by editors may use \n.
    set text [string map [list "\r\n" "\r" "\n" "\r"] $msg]

    foreach segment [split $text "\r"] {
        if {[string range $segment 0 3] ne "PID|"} {
            continue
        }
        set fields [split $segment "|"]
        set name [lindex $fields 5]                    ;# PID-5: patient name
        set last_name [lindex [split $name "^"] 0]     ;# PID-5.1: last name
        if {[string toupper $last_name] eq "ZZTEST"} {
            return KILL
        }
    }
    return CONTINUE
}
