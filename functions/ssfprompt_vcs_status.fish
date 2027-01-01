# Runs in a separate `fish --no-config`, so helpers must be in this file.
function ssfprompt_vcs_status --description 'Print the version control status of the current directory'
    switch (__ssfprompt_repo_type)
        case jj
            __ssfprompt_jj
        case git
            __ssfprompt_git
    end
end

# Also runs in the interactive shell before each prompt, so only use builtins.
function __ssfprompt_repo_type
    set -l dir (pwd -P 2>/dev/null)
    or return
    while true
        if test -d $dir/.jj
            echo jj
            return
        else if test -e $dir/.git
            echo git
            return
        end
        test $dir = /; and return 1
        set dir (path dirname $dir)
    end
end

function __ssfprompt_colored
    set_color $argv[1]
    echo -n -- $argv[2]
    set_color normal
end

function __ssfprompt_git
    set -l branch
    set -l commit
    set -l ahead 0
    set -l behind 0
    set -l unstaged 0
    set -l staged 0
    set -l untracked 0
    # --no-optional-locks: don't get in the way of commands the user runs meanwhile
    for line in (git --no-optional-locks status --porcelain=v2 --branch 2>/dev/null)
        switch $line
            case '# branch.head *'
                set branch (string replace '# branch.head ' '' -- $line)
            case '# branch.oid *'
                set commit (string sub -s 14 -l 7 -- $line)
            case '# branch.ab *'
                string match -qr '\+(?<ahead>\d+) -(?<behind>\d+)' -- $line
            case '? *'
                set untracked (math $untracked + 1)
            case '1 *' '2 *' 'u *'
                string match -qr '^. .\.' -- $line; or set unstaged (math $unstaged + 1)
                string match -qr '^. \.' -- $line; or set staged (math $staged + 1)
        end
    end
    test -n "$branch"; or return
    test "$branch" = '(detached)'; and set branch $commit

    set -l gitdir (git rev-parse --absolute-git-dir)
    set -l action
    if test -d $gitdir/rebase-merge -o -d $gitdir/rebase-apply
        set action '|rebase'
    else if test -e $gitdir/MERGE_HEAD
        set action '|merge'
    else if test -e $gitdir/CHERRY_PICK_HEAD
        set action '|cherry-pick'
    else if test -e $gitdir/REVERT_HEAD
        set action '|revert'
    else if test -e $gitdir/BISECT_LOG
        set action '|bisect'
    end

    set -l counts
    test $unstaged -gt 0; and set -a counts "!$unstaged"
    test $staged -gt 0; and set -a counts "+$staged"
    test $untracked -gt 0; and set -a counts "?$untracked"
    set -l misc
    set -q counts[1]; and set misc "["(string join '|' -- $counts)"]"
    test $ahead -gt 0; and set misc "$misc ⇡$ahead"
    test $behind -gt 0; and set misc "$misc ⇣$behind"

    __ssfprompt_colored yellow \uf418" $branch$action"
    __ssfprompt_colored red "$misc"
end

# Cancelling a lookup kills its child processes. Killed, jj can leave a stale
# .git/index.lock, so make it a grandchild; `exit` stops sh from exec'ing it.
function __ssfprompt_jj_log
    sh -c 'jj log --no-graph --color never "$@"; exit' sh $argv 2>/dev/null
end

function __ssfprompt_jj
    # Only this call snapshots the working copy; the others reuse the result.
    set -l change (__ssfprompt_jj_log -r @ -T '
        change_id.shortest() ++ "\0" ++
        if(conflict, "true", "") ++ "\0" ++
        if(empty, "", self.diff().files().map(|f| f.status_char()).join("")) ++ "\0"' | string split0)
    set -q change[1]; or return

    set -l bookmark (__ssfprompt_jj_log --ignore-working-copy -n 1 \
        -r 'coalesce(ancestors(@) & bookmarks(), root())' -T '
        commit_id ++ "\0" ++
        if(root, "root()", bookmarks.join(" ")) ++ "\0" ++
        if(local_bookmarks, local_bookmarks.first().name(), "") ++ "\0"' | string split0)

    set -l counts
    for kind in M A D R C
        set -l count (string match -a $kind -- (string split '' -- $change[3]) | count)
        test $count -gt 0; and set -a counts $kind$count
    end
    set -l misc
    set -q counts[1]; and set misc "["(string join '|' -- $counts)"]"

    if test "$bookmark[2]" != 'root()'
        set -l ahead (jj log --ignore-working-copy --count -r "$bookmark[1]..@ ~ empty()" 2>/dev/null)
        test "$ahead" -gt 0 2>/dev/null; and set misc "$misc ↑$ahead"
    end

    if test -n "$bookmark[3]"
        # Matched by name here rather than in a revset, so jj never parses the name.
        set -l remotes (jj bookmark list --ignore-working-copy --tracked --color never -T '
            if(remote && remote != "git",
              name ++ "\0" ++ tracking_ahead_count.lower() ++ "\0" ++
              tracking_behind_count.lower() ++ "\0")' 2>/dev/null | string split0)
        # The counts are the remote's, so its "behind" is our "ahead".
        while set -q remotes[3]
            set -l name $remotes[1]
            set -l remote_ahead $remotes[2]
            set -l remote_behind $remotes[3]
            set -e remotes[1..3]
            test "$name" = "$bookmark[3]"; or continue
            test $remote_behind -gt 0; and set misc "$misc ⇡$remote_behind"
            test $remote_ahead -gt 0; and set misc "$misc ⇣$remote_ahead"
            break
        end
    end

    __ssfprompt_colored yellow "󰣁 $bookmark[2]"
    __ssfprompt_colored cyan "($change[1])"
    __ssfprompt_colored red "$misc"
    test -n "$change[2]"; and __ssfprompt_colored magenta ' [⚡]'
end
