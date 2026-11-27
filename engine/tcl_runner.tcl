# Used when Python's built-in Tcl (tkinter) is not available: the engine runs
#   tclsh tcl_runner.tcl <filter.tcl>
# with the message on stdin, and reads the disposition from stdout.
set filter_path [lindex $argv 0]
source $filter_path
fconfigure stdin -translation binary -encoding utf-8
puts -nonewline [filter_message [read stdin]]
