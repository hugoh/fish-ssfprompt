status is-interactive; or exit

set -g fish_prompt_pwd_dir_length 0

set -g fish_color_user blue
set -g fish_color_host green
set -g fish_color_cwd cyan
set -g fish_color_separator yellow
set -g fish_color_separator_error red

set -g __ssfprompt_vcs ''

# Before a command too: after `exec`, SIGUSR1 would kill the program that replaced the shell.
function __ssfprompt_cancel --on-event fish_preexec --on-event fish_exit
    if set -q __ssfprompt_pid
        kill $__ssfprompt_pid (command pgrep -P $__ssfprompt_pid) 2>/dev/null
        command rm -rf $__ssfprompt_dir
        set -e __ssfprompt_pid
    end
end

function __ssfprompt_start --on-event fish_prompt
    __ssfprompt_cancel
    set -g __ssfprompt_vcs ''
    set -l definition (functions --details ssfprompt_vcs_status)
    # Loaded along with the stock function only: an override may have something to show anywhere.
    if functions -q __ssfprompt_repo_type
        __ssfprompt_repo_type >/dev/null; or return
    end
    set -l tmp $TMPDIR /tmp
    # Each lookup has its own directory, so a cancelled one can't be mistaken for this one.
    set -g __ssfprompt_dir (command mktemp -d $tmp[1]/ssfprompt.XXXXXX 2>/dev/null)
    or return
    set -l fish (status fish-path)
    command $fish --no-config -c '
        source $argv[1]
        ssfprompt_vcs_status >$argv[2]/partial
        command mv $argv[2]/partial $argv[2]/status
        and kill -USR1 $argv[3]
    ' $definition $__ssfprompt_dir $fish_pid </dev/null >/dev/null 2>&1 &
    set -g __ssfprompt_pid $last_pid
    # A job would block `exit`. Disowned processes don't trigger
    # --on-process-exit, hence the signal.
    builtin disown $__ssfprompt_pid
end

function __ssfprompt_render --on-signal SIGUSR1
    set -q __ssfprompt_pid; and test -e $__ssfprompt_dir/status; or return
    set -g __ssfprompt_vcs (command cat $__ssfprompt_dir/status | string collect)
    command rm -rf $__ssfprompt_dir
    set -e __ssfprompt_pid
    test -n "$__ssfprompt_vcs"; and commandline -f repaint
end
