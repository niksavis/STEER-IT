from steer_it import cockpit_rules as rules

OTHER_USER, NOT_KNOWN, LEFT, CODEX, ONLY, STILL, NOT_LISTED, NOT_CHECKED = "other-user", "not-known", "left", "codex", "only", "still", "not-listed", "not-checked"
NO_COCKPIT, NO_ANSWER, RECEIVER = "no-cockpit", "no-answer", "receiver"
ONLY_LEAD, NOBODY, TWO, HIDDEN, NO_WAIT, NO_LEAD, HELD, LOG = "only-lead", "nobody", "two", "hidden", "no-wait", "no-lead", "held", "log"
ROOM, AWAY, EMPTY, NO_ENDED, NO_HELPER, NO_IDLE = "room", "away", "empty", "no-ended", "no-helper", "no-idle"
NO_LIST, NO_TABS, NO_TMUX, CRASHED, NOT_OPEN, OTHER_FOLDERS = "no-list", "no-tabs", "no-tmux", "crashed", "not-open", "other-folders"
NO_SESSION, NO_TAB, TWO_TABS, OTHER_TAB, OPENS, IN_FRONT, NOT_FREE = "no-session", "no-tab", "two-tabs", "other-tab", "opens", "in-front", "not-free"
BUSY, TYPED, TEXT, LONG = "busy-session", "typed", "text", "long"
SEEN, OF_A_PERSON, HAS_TABS, STILL_RUNS = "seen", "of-a-person", "has-tabs", "still-runs"
NO_PAGE, NO_WORKSPACE = "no-page", "no-workspace"
NO_TABS_HERE, STARTS, LOOKS, OLD_AGAIN, ANSWER_WAITS = "no-tabs-here", "starts", "looks", "old-again", "answer-waits"
PERSONS, NO_KEY, NO_MEANING, NOT_BY_PRESS, ONLY_PERSON, NONE_CHOSEN, PRIVATE, NOT_SHOWN = "persons", "no-key", "no-meaning", "not-by-press", "only-person", "none-chosen", "private", "not-shown"
UNSURE = rules.UNSURE
REFUSED = (OTHER_USER, NOT_KNOWN, LEFT, CODEX)
STEP = "A person makes a running session the Orchestrator once, in a terminal: steer move NAME --role orchestrator"
WORDS = {
    OTHER_USER: "the cockpit answers only its own user",
    NOT_KNOWN: "the cockpit does not know this message. Close it and open it again with steer, so that both have the same version",
    LEFT: "the program that asked is gone",
    CODEX: "The cockpit is private: steer cockpit does not run in a Codex or Copilot session. To see the sessions, run: steer needs --json",
    ONLY: "only a person in a terminal and the Orchestrator or the Overseer that STEER-IT knows see the cockpit, and STEER-IT does not know this caller as one of them. " + STEP,
    ONLY_LEAD: "only a person in a terminal and the Orchestrator that STEER-IT knows act on the cockpit, and STEER-IT does not know this caller as one of them. " + STEP,
    STILL: "the cockpit drew nothing in the last 5 seconds: a session has the whole window, or the cockpit is busy",
    NOT_LISTED: "the cockpit does not list your session yet, so it cannot check it. Ask again in some seconds",
    NOT_CHECKED: "the cockpit could not check who asks. A state file of STEER-IT can be damaged",
    NO_COCKPIT: "no open cockpit listens. Open one with steer, or without a terminal with: steer cockpit open. A cockpit that opened while another one ran does not listen",
    NO_ANSWER: "the cockpit gave no answer that this version of STEER-IT knows",
    RECEIVER: "the program that listens is not a cockpit of STEER-IT that a person started. A person opens one with steer in a terminal of its own",
    rules.KEY: "busy: the person pressed a key or clicked in the last 10 seconds",
    rules.BOX: "busy: a panel, a question, a note or a session is open in the cockpit",
    rules.DOCKED: "busy: the keyboard is not in the cockpit. A session is open beside it or in front of it, or another pane of Herdr has the keyboard",
    rules.TAB: "busy: the person used the open session a short time ago. The command works after 5 minutes without a key",
    rules.SMALL: "busy: the window is too small to show the person what an action did",
    rules.KEYBOARD: "busy: STEER-IT cannot tell where the keyboard is",
    rules.ANOTHER: "busy: another action still runs",
    rules.LIMIT: "busy: the limit is 5 tries in 10 seconds",
    rules.LATE: "busy: the cockpit did not take the action within a second, so it did not run",
    rules.GONE: "the program that asked did not wait, so the action did not run",
    UNSURE: "not known: the action may have run. Look at the state: steer cockpit state",
    NOBODY: "no session in the cockpit has this name or id",
    TWO: "two sessions or more have this name. Use the id of one",
    HIDDEN: "the list hides this session now, so nothing was chosen",
    NO_WAIT: "no session waits for the person",
    NO_LEAD: "no Orchestrator runs",
    HELD: "a session waits on a permission or a choice, so an action can only choose a session that waits or go back",
    NO_LIST: "STEER-IT could not read the running sessions or their tabs",
    NO_TABS: "the tabs of STEER-IT did not answer",
    NO_TMUX: "the cockpit needs tmux for its tabs",
    CRASHED: "the cockpit stopped with an error that no terminal showed. A person reads it and starts the cockpit again with steer",
    NOT_OPEN: "no cockpit with tabs runs. Open one with: steer cockpit open",
    OTHER_FOLDERS: "the running cockpit has another value than this session for",
    NO_SESSION: "not exactly one running background session of Claude Code has this name. To see the names, run: steer needs --json",
    NO_TAB: "no tab that steer cockpit open or a person opened shows this session. Open one with: steer cockpit open NAME",
    TWO_TABS: "two tabs or more show this session, so STEER-IT cannot tell which one is meant",
    OTHER_TAB: "another tab of STEER-IT shows this session already",
    OPENS: "the tab does not show the session yet. Ask again in some seconds",
    IN_FRONT: "busy: the person has this tab in front",
    NOT_FREE: "the input of the session is not free",
    BUSY: "the session does not rest. It takes a text when it is idle",
    TYPED: "not known: the text was typed, and STEER-IT did not see that the session took it. Look at the tab before you try again: steer cockpit read NAME",
    TEXT: "the text must be one line of 1 to 2000 characters and must not start with / ! # @ or &",
    LONG: "the text is too long for this tab: it may not stand whole in the input line, and then STEER-IT could not check it before the Enter. Nothing was typed. Send it with steer mail send NAME TEXT, or write it into a file and name the file here",
    SEEN: "busy: a terminal shows the cockpit",
    OF_A_PERSON: "a person opened this cockpit, so only a person closes it",
    HAS_TABS: "the cockpit still has open tabs. Close them first",
    STILL_RUNS: "the cockpit got the signal to end and still runs",
    LOG: "STEER-IT cannot write the log of the actions, so the action did not run",
    ROOM: "the window is too small for this page or for a list that scrolls",
    AWAY: "the details, the last changes or the ended sessions show. Hide them first: steer cockpit back",
    EMPTY: "no session runs, so there is no board",
    NO_ENDED: "no session has ended",
    NO_HELPER: "no idle helper is hidden",
    NO_IDLE: "no idle session is folded away",
    NO_TABS_HERE: "this cockpit runs without the tabs of STEER-IT, so it cannot load another version. A person closes it with q and runs steer again",
    STARTS: "busy: the cockpit starts a session now",
    ANSWER_WAITS: "an answer of the person did not reach its session yet, and it would not go out after a load. Ask again when it is there",
    LOOKS: "the cockpit still reads the version that is installed. Ask again in some seconds",
    PERSONS: "a person opened this cockpit. steer cockpit press and steer cockpit read without a name work only in a cockpit that steer cockpit open started for an agent. This works beside every cockpit: steer cockpit read --page board --size 200x50",
    NO_PAGE: "steer cockpit read prints a page at a size only with both --page and --size, and without a name",
    NO_WORKSPACE: "the goals need a workspace, and this folder is in none",
    NO_KEY: "the cockpit has no key with this name",
    NO_MEANING: "the list of steer cockpit keys names no action for this key on the page that shows",
    NOT_BY_PRESS: "steer cockpit press does not do this key on the page that shows",
    ONLY_PERSON: "only a person does this",
    NONE_CHOSEN: "no session is selected",
    PRIVATE: "the text of a Codex or Copilot session is private, so no agent opens its screen",
    NOT_SHOWN: "STEER-IT could not show the screen of this session, so the page is as before. Its tab can be open now",
    OLD_AGAIN: "the installed version did not start, so the cockpit before it runs again and shows why",
}
