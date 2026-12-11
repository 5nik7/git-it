# Only the renderer runs in the background. Git keeps its stdin and the parent
# owns results, prompts and cleanup. The worker uses a private pipe as its timer.
# shellcheck shell=bash
progress_symbol() {
    local role=$1 default=$2 ascii=$3 symbol
    ui_icon "progress.bar.$role" "$default" 2; symbol=$REPLY
    if [[ -z $symbol && $UI_ICON_MODE != never && $role == @(left|right) ]]; then REPLY=''; return; fi
    if [[ ${#symbol} == 1 && $symbol != *[[:cntrl:]]* ]]; then
        ui_cell_width "$symbol"
        if ((REPLY==1)); then REPLY=$symbol; return; fi
    fi
    REPLY=$ascii
}

# Address each cell directly from right to left. A stale column clamps to
# the current right edge and the next CHA cancels any pending automatic wrap.
progress_span() {
    local text=$1 style=$2 i
    [[ -n $text ]] || return 0
    row+=$style
    for ((i=${#text}-1;i>=0;i--)); do
        row+=$'\e['${column}G${text:i:1}
        column=$((column-1))
    done
    row+=$reset
}

progress_clear_footer() {
    if [[ -n ${PROGRESS_FLOAT_FD:-} ]]; then
        exec {PROGRESS_FLOAT_FD}>&-
        PROGRESS_FLOAT_FD=''
        # A resize trap can interrupt wait before the reader has closed its pane.
        while ! wait "$PROGRESS_FLOAT_PID" 2>/dev/null; do
            kill -0 "$PROGRESS_FLOAT_PID" 2>/dev/null || break
        done
        return 0
    fi
    ((PROGRESS_DRAWN)) || return 0
    local geometry rows=${LINES:-24}
    if command -v stty >/dev/null 2>&1 && geometry=$(stty size <&2 2>/dev/null); then
        [[ ${geometry%% *} != 0 ]] && rows=${geometry%% *}
    fi
    if [[ ${PROGRESS_LAYOUT:-inline} == bottom ]]; then
        if ((rows>1)); then printf '\033D\033[A\0337\033[B\033[9999M\0338' >&2; fi
    elif [[ $rows == 1 || $rows == 2 ]]; then
        printf '\r\n' >&2
    else
        printf '\r\033[A\033[9999M' >&2
    fi
    PROGRESS_DRAWN=0
}

progress_worker() {
    local label=$1 completed=$2 total=$3 owner=$4 mode=$UI_PROGRESS
    trap - EXIT INT TERM HUP
    local width=80 height=24 resize=1 frame=0 spinner='' shown='' row column reserve
    local prefix suffix length inner filled left right empty fill body rest point
    local install_prefix=${TERMUX__PREFIX:-${PREFIX:-}} guard=$'\eD' helper=${BASH_SOURCE[0]%/*}/tmux_progress.py stopping=0
    PROGRESS_LAYOUT=bottom PROGRESS_FLOAT_FD='' PROGRESS_FLOAT_PID=''
    if [[ -n ${TMUX:-}${TMUX_PANE:-} ]]; then
        PROGRESS_LAYOUT=tmux
        [[ -r $helper ]] && command -v python3 >/dev/null 2>&1 || return 0
        trap '' PIPE
    elif [[ $install_prefix == */com.termux/files/usr ||
            ( -n ${TERMUX_VERSION:-} && $install_prefix == */usr ) ]]; then
        PROGRESS_LAYOUT=inline
        [[ ${progress_fresh_line:-0} == 1 ]] || guard+=$'\eD'
    fi
    local geometry term_rows term_columns
    local reset='' fill_style='' empty_style='' boundary_style='' percent_style='' label_style=''
    local frames=$'|/-\\' braille='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
    # Some C locales index strings by byte. Use whole, single-cell frames
    # there without changing Git's environment or the caller's locale.
    if [[ $UI_ICON_MODE != never && ${#braille} == 10 ]]; then frames=$braille; fi
    progress_symbol left '[' '['; left=$REPLY
    progress_symbol right ']' ']'; right=$REPLY
    progress_symbol empty '-' '-'; empty=$REPLY
    progress_symbol filled '━' '#'; fill=$REPLY
    if color_enabled 2; then
        reset=$'\e[0m'
        printf -v fill_style '\033[%sm' "${UI_COLORS[progress.filled]:-${UI_COLORS[96]:-96}}"
        printf -v percent_style '\033[%sm' "${UI_COLORS[progress.percentage]:-${UI_COLORS[96]:-96}}"
        printf -v empty_style '\033[%sm' "${UI_COLORS[progress.empty]:-${UI_COLORS[90]:-90}}"
        printf -v boundary_style '\033[%sm' "${UI_COLORS[progress.surround]:-${UI_COLORS[90]:-90}}"
        printf -v label_style '\033[%sm' "${UI_COLORS[94]:-94}"
    fi
    # The function can return on EOF before the worker shell's EXIT trap runs.
    # Keep cleanup state in that process, outside function-local scope.
    PROGRESS_DRAWN=0
    trap progress_clear_footer EXIT
    trap 'stopping=1' HUP TERM
    trap 'resize=1' WINCH
    while (( ! stopping )) && kill -0 "$owner" 2>/dev/null; do
        # EOF or a stop message ends the worker immediately. A timeout draws
        # the next frame; a short operation finishes before its first frame.
        local rc=0
        IFS= read -r -t 0.15 _ || rc=$?
        ((rc>128 && !stopping)) || break
        # A background worker may miss WINCH. Refresh periodically even when
        # the Git child is quiet and the inherited shell dimensions are stale.
        if ((resize || frame % 3 == 0)); then
            width=${COLUMNS:-80} height=${LINES:-24}
            if command -v stty >/dev/null 2>&1; then
                if geometry=$(stty size <&2 2>/dev/null); then
                    term_rows=${geometry%% *} term_columns=${geometry##* }
                    [[ $term_rows =~ ^[1-9][0-9]{0,3}$ ]] && height=$term_rows
                    [[ $term_columns =~ ^[1-9][0-9]{0,3}$ ]] && width=$term_columns
                fi
            fi
            [[ $width =~ ^[1-9][0-9]{0,3}$ ]] || width=80
            [[ $height =~ ^[1-9][0-9]{0,3}$ ]] || height=24
            ((width>1)) && ((width-=1))
            resize=0
        fi
        ((frame+=1))
        if [[ $PROGRESS_LAYOUT != tmux ]] && ((height<3 || width<2)); then progress_clear_footer; continue; fi
        prefix='' suffix='' shown=$label inner=0 row=''
        if [[ $mode != bar ]]; then spinner=${frames:frame%${#frames}:1}; prefix="$spinner "; fi
        if ((total>0)); then suffix=" $completed/$total $((completed*100/total))%"; fi
        length=$((width-${#prefix}-${#suffix}))
        if [[ $mode != spinner && ( $mode == bar || $total -gt 0 ) ]]; then
            inner=$((length-${#left}-${#right}-1))
            if ((inner>0)); then
                # Clip the activity only after reserving room for the meter.
                reserve=$((inner < 8 ? 1 : 8))
                length=$((inner-reserve))
                ((length<=${#label})) || length=${#label}
                inner=$((inner-length))
                if ((inner>0)); then
                    if ((total)); then
                        filled=$((completed*inner/total))
                        printf -v body '%*s' "$filled" ''; body=${body// /"$fill"}
                        printf -v rest '%*s' "$((inner-filled))" ''; rest=${rest// /"$empty"}
                    else
                        point=$((frame%inner))
                        printf -v body '%*s' "$point" ''; body=${body// /"$empty"}
                        printf -v rest '%*s' "$((inner-point-1))" ''; rest=${rest// /"$empty"}
                    fi
                fi
            fi
        fi
        ((length>=0)) || length=0
        shown=${shown:0:length}
        if ((width<${#suffix}+${#prefix})); then
            shown=${suffix# }; [[ -n $shown ]] || shown=$spinner
            shown=${shown:0:width}
            column=${#shown}
            progress_span "$shown" "$percent_style"
        else
            column=$((${#prefix}+${#shown}+${#suffix}))
            if ((inner>0)); then column=$((column+1+${#left}+inner+${#right})); fi
            progress_span "$suffix" "$percent_style"
            if ((inner>0)); then
                progress_span "$right" "$boundary_style"
                progress_span "$rest" "$empty_style"
                if ((total)); then
                    progress_span "$body" "$fill_style"
                else
                    progress_span "$fill" "$fill_style"
                    progress_span "$body" "$empty_style"
                fi
                progress_span " $left" "$boundary_style"
            fi
            progress_span "$shown" "$label_style"
            progress_span "$prefix" "$fill_style"
        fi
        case $PROGRESS_LAYOUT in
            tmux)
                if [[ -z $PROGRESS_FLOAT_FD ]]; then
                    exec {PROGRESS_FLOAT_FD}> >(exec python3 -B "$helper" stream --rows 1) || break
                    PROGRESS_FLOAT_PID=$!
                fi
                printf '%s\n' "$row" 1>&"$PROGRESS_FLOAT_FD" 2>/dev/null || break ;;
            inline)
                reserve=''
                ((PROGRESS_DRAWN)) || reserve=$guard
                PROGRESS_DRAWN=1
                printf '%s\r\033[A\033[9999M\033D\r%s\r' "$reserve" "$row" >&2 ;;
            bottom)
                PROGRESS_DRAWN=1
                printf '\033D\033[A\0337\033[B\033[9999M\033[9999B\r%s\0338' "$row" >&2 ;;
        esac
    done
}

progress_start() {
    progress_stop
    [[ ${JSON:-0} == 0 && ${DRY_RUN:-0} == 0 && ${NO_PROGRESS:-0} == 0 && -t 1 && -t 2 && ${TERM:-dumb} != dumb ]] || return 0
    ui_prepare
    [[ $UI_PROGRESS != none ]] || return 0
    local completed=${2:-0} total=${3:-0} label=$1 i ch clean='' owner=$BASHPID
    [[ $completed =~ ^[0-9]{1,9}$ && $total =~ ^[0-9]{1,9}$ ]] || { completed=0; total=0; }
    completed=$((10#$completed)) total=$((10#$total)); ((completed<=total)) || completed=$total
    # Width is measured in cells. Keep untrusted activity labels inert and
    # single-width, including paths containing control bytes or wide glyphs.
    for ((i=0;i<${#label} && i<200;i++)); do
        ch=${label:i:1}
        if [[ $ch == [\ -~] ]]; then clean+=$ch
        else printf -v ch '\\u%04x' "'$ch"; clean+=$ch; fi
    done
    if exec {PROGRESS_FD}> >(progress_worker "$clean" "$completed" "$total" "$owner"); then PROGRESS_PID=$!; fi
    return 0
}

progress_stop() {
    [[ -n ${PROGRESS_PID:-} ]] || return 0
    if [[ -n ${PROGRESS_FD:-} ]]; then exec {PROGRESS_FD}>&-; PROGRESS_FD=''; fi
    kill "$PROGRESS_PID" 2>/dev/null || :
    wait "$PROGRESS_PID" 2>/dev/null || :
    PROGRESS_PID=''
}

progress_run() {
    local label=$1 rc controlling_tty=0; shift
    if { : </dev/tty; } 2>/dev/null; then controlling_tty=1; fi
    # Hooks and credentials can reopen /dev/tty despite the redirects below.
    # A floating pane owns a separate surface throughout those calls.
    if ((controlling_tty)) && [[ -z ${TMUX:-}${TMUX_PANE:-} ]]; then progress_stop
    else progress_start "$label" "${progress_completed:-0}" "${progress_total:-0}"; fi
    "$@" >/dev/null 2>&1; rc=$?
    if ((controlling_tty)); then progress_fresh_line=0; fi
    progress_stop
    return "$rc"
}
