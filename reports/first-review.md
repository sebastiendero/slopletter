# Slop Letter · First editorial pass

16 December 2026 · Repository checks only. No software or model was tested.

### First test candidate — Parley

A [LocalLLaMA post](https://www.reddit.com/r/LocalLLaMA/comments/1ymfe1b/got_fish_realtime1mini_fullduplex_s2pro_running/) describes a local voice agent on one 32 GB GPU. The [repository](https://github.com/abhinand5/parley-voice-agent) identifies distinct licenses for the MIT code, Realtime1-Mini and S2-Pro. S2-Pro carries the Fish Audio Research License. Anyone considering a product should check the model terms separately. A useful test would measure interruption handling and peak memory while a tool runs.

### Easiest reader experiment — LocalGPT

[Show HN](https://news.ycombinator.com/item?id=50914919) surfaced a [mobile client](https://github.com/yazinsai/localgpt) that connects to an existing model server by QR code or URL. Inference stays on the server. Try it on the same home network as Ollama and compare setup time with the existing mobile browser experience.

### Watch — Minibrain

[Reddit](https://www.reddit.com/r/LocalLLaMA/comments/1yme52o/minibrain_train_evaluate_and_run_your_own_ai) pointed to [Minibrain](https://github.com/getminibrain/minibrain), an Apache-2.0 project covering training, evaluation and serving. The useful question is how much setup it saves on a small existing dataset. Hold a recommendation until someone runs the full workflow.
