extends SceneTree
# Which texts of teamlead/locale.gd the player meets in which chapter, for the text editor's chapter filter.
# Story scenes and tasks say their chapter in their own files; locale keys don't, their conditions live in
# code. So this plays runs with the real screen built after every step (headless, nothing shown) and
# writes down every key that went on screen: data/text_chapters.json, {key: ["1", "2", "endless"]};
# story scenes and talks it played go in as "scene:<id>".
# Choices are random, so more runs see rarer branches. The local save is put back afterwards.
# Run: Godot --headless --path . -s tools/text_chapters.gd -- [story runs] [endless runs]
const Loc = preload("res://teamlead/locale.gd")
const C = preload("res://teamlead/content.gd")
const DevTest = preload("res://teamlead/devtest.gd")
const OUT := "res://data/text_chapters.json"
# Runs write the save and unlock achievements: both are copied aside first and put back at the end. If a run
# was killed halfway, the copies are still there, and the next start puts them back before anything else.
const KEEP := ["user://save.bin", "user://settings.cfg"]
const ASIDE := "user://text_chapters_aside/"
const MAX_STEPS := 6000

var main
var rng := RandomNumberGenerator.new()
var found := {}   # key -> {"1": true, ...}
var reached := {} # how far runs got, for the report


var runs: Array = []  # [mode, n, chapter to start in] still to play
var steps := 0
var last := ""
var started := false


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	var story_runs := int(args[0]) if args.size() > 0 else 12
	var endless_runs := int(args[1]) if args.size() > 1 else 4
	# A random player rarely gets past the probation, so most story runs start later: the stand-in of
	# tools/test.sh plays up to that chapter unrecorded, and the random player takes over from there.
	for i in story_runs:
		runs.append(["story", i, [1, 1, 2, 3, 4][i % 5]])
	for i in endless_runs:
		runs.append(["endless", i, 0])
	_set_aside()
	main = load("res://main.tscn").instantiate()
	root.add_child.call_deferred(main)


# One step a frame, so the screens built along the way are freed as in the game.
func _process(_delta: float) -> bool:
	if not main.is_inside_tree():
		return false
	if not started:
		started = true
		Loc.lang = "ru"
		Loc.seen = {}
		main._render() # the title
		_take("1")
		_take_also("endless")
		# The setup screen before a run, once for each mode: what it offers differs.
		for mode in ["story", "endless"]:
			main.pick_mode = mode
			main.setup_open = true
			main._render()
			_take("1" if mode == "story" else "endless")
		main.setup_open = false
		return false
	var r = main.rules
	if steps == 0:
		if runs.is_empty():
			_finish()
			return true
		_start(runs[0])
	if steps >= MAX_STEPS or not _step(r):
		reached["%s%d from %d" % runs[0]] = last
		runs.pop_front()
		steps = 0
		return false
	steps += 1
	main._read_all()
	main._render()
	if r.phase == "story":
		Loc.seen["scene:" + r.story["id"]] = true
	_take(_where(r))
	last = "%s day %d %s" % [_where(r), r.day, r.phase]
	return false


func _finish() -> void:
	Loc.seen = null
	_put_back()
	var out := {}
	for k in found:
		var list: Array = found[k].keys()
		list.sort()
		out[k] = list
	var f := FileAccess.open(OUT, FileAccess.WRITE)
	f.store_string(JSON.stringify(out, " ", true))
	f.close()
	print("keys seen: %d" % out.size())
	for k in reached:
		print("  %s: %s" % [k, reached[k]])


# The aside folder holds a copy of each kept file, or a "<name>.none" marker if there was none.
func _set_aside() -> void:
	if DirAccess.dir_exists_absolute(ASIDE):
		return # left by a killed run: those are the player's files, keep them
	DirAccess.make_dir_recursive_absolute(ASIDE)
	for path in KEEP:
		var name: String = path.get_file()
		if FileAccess.file_exists(path):
			DirAccess.copy_absolute(path, ASIDE + name)
		else:
			FileAccess.open(ASIDE + name + ".none", FileAccess.WRITE).close()


func _put_back() -> void:
	for path in KEEP:
		var name: String = path.get_file()
		if FileAccess.file_exists(ASIDE + name):
			DirAccess.copy_absolute(ASIDE + name, path)
			DirAccess.remove_absolute(ASIDE + name)
		elif FileAccess.file_exists(ASIDE + name + ".none"):
			if FileAccess.file_exists(path):
				DirAccess.remove_absolute(path)
			DirAccess.remove_absolute(ASIDE + name + ".none")
	DirAccess.remove_absolute(ASIDE)


# The title is seen before either mode: what _take("1") just filed goes under "endless" as well.
func _take_also(where: String) -> void:
	for k in last_taken:
		found[k][where] = true


var last_taken: Array = []


func _take(where: String) -> void:
	last_taken = Loc.seen.keys()
	for k in Loc.seen:
		if not found.has(k):
			found[k] = {}
		found[k][where] = true
	Loc.seen.clear()


func _where(r) -> String:
	return str(r.chapter) if r.story_mode() else "endless"


func _start(run: Array) -> void:
	var mode: String = run[0]
	var n: int = run[1]
	rng.seed = 1000 + n + (500 if mode == "endless" else 0)
	var bosses: Array = C.BOSS_KINDS
	var profiles: Array = C.PROFILES.keys()
	main.setup_open = false
	main.rules.start_run(rng.randi() % 1000000, bosses[n % bosses.size()], profiles[n % profiles.size()], mode)
	main.rules.tips = n % 2 == 0
	var from: int = run[2]
	if from > 1:
		for attempt in DevTest.ATTEMPTS:
			if DevTest.reach(main.rules, "chapter%d" % from):
				break
			main.rules.start_run(rng.randi() % 1000000, bosses[n % bosses.size()], profiles[n % profiles.size()], mode)
		Loc.seen.clear()
	last = ""


# One move by a player who answers at random and sometimes uses the lead's own tools; false when the run is over.
func _step(r) -> bool:
	if not r.convo.is_empty():
		var choices: Array = r.convo_choices()
		if choices.is_empty() or rng.randf() < 0.3:
			r.convo_choose("end")
		else:
			r.convo_choose(_pick(choices))
		return true
	match r.phase:
		"story":
			if r.story["wait"] == "line":
				r.story_next()
			else:
				r.story_choose(_pick(r.story_choices())["i"])
		"standup":
			r.standup_close()
		"event":
			r.resolve_event(_pick(r.events[0]["choices"]))
		"plan":
			_plan(r)
		"review":
			r.answer_review(_pick(r.review_choices(r.review[0])))
		"report":
			r.continue_report()
		"evening":
			r.next()
		"draft":
			if r.draft_picked.size() < 3 and not r.candidates.is_empty():
				r.draft_toggle(_pick(r.candidates)["id"])
			else:
				r.draft_start()
		"chapter_end":
			if not r.next_chapter_ready():
				return false
			r.start_next_chapter()
		_:
			return false
	return true


func _pick(list: Array):
	return list[rng.randi() % list.size()]


# A day as the player has it: the morning's cards handed out, "get to work" (midday scenes, complications),
# then now and then a one-on-one, Irina or a look at someone's task, and the day ends.
func _plan(r) -> void:
	if not r.pending.is_empty():
		r.persuade(_pick(["order", "honest", "flatter", "boss", "promise", "back_off"]))
		return
	for t in r.inbox():
		if rng.randf() < 0.15 and r.can_decline(t):
			r.decline(t["uid"])
			return
		_assign(r, t)
		if not r.pending.is_empty():
			return
	if r.step == "triage":
		r.start_work()
		return
	var roll := rng.randf()
	var team: Array = r.team.filter(func(p): return r.available(p))
	if roll < 0.15 and not team.is_empty():
		var p = _pick(team)
		if r.can_talk(p):
			r.start_talk(p)
			return
	if roll < 0.25 and r.can_visit():
		r.visit_boss()
		return
	var tasks: Array = []
	for p in r.team:
		tasks += r.queue_of(p).filter(func(t): return r.can_intervene(t))
	if roll < 0.4 and not tasks.is_empty():
		r.intervene(_pick(tasks)["uid"])
		return
	r.end_day()


func _assign(r, t: Dictionary) -> void:
	var best := ""
	var best_score := -99.0
	for p in r.team:
		if not r.available(p) or r.people[p]["absent"]:
			continue
		var load := 0.0
		for q in r.queue_of(p):
			load += q["size"] - q["progress"]
		var score: float = 0.7 * r.people[p]["skills"][t["cat"]] - load + rng.randf()
		if score > best_score:
			best = p
			best_score = score
	if best != "":
		r.assign(t["uid"], best)
