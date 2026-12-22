# Recorder search validation

The integration can submit searches to a recorder and use indexed event pictures
as search targets. Recorder capabilities and firmware determine which searches
can complete. Search tasks are deleted after results are collected.

## Read-only diagnostic

Run the probe locally from the project root with the test dependencies installed.
It prompts for the recorder password and does not save pictures or credentials.
Use the recorder's origin and a channel you are authorized to search.

```bash
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode text
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode image-check
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode model-check
python -m scripts.probe_acuseek --host http://RECORDER --username USER --channel 1 --mode picture
```

Use `--minutes` to expand the search window up to 1,440 minutes. The model check
tries an uploaded picture and, if needed, a recorder URL. These checks submit
temporary search or modelling requests and leave device configuration unchanged.

## Hardware findings

On the authorized test recorder, an indexed JPEG could be retrieved with
authentication. Both the integration and the recorder's own AcuSeek interface
failed to return text-search results during the check. The recorder reported a
model-loading error to the integration. The selected channel's reported
analysis engines were still analysing.

The SDK's human picture-search flow requires target modelling before submitting
the search. The integration now follows this sequence. On the tested recorder,
both uploaded-picture and URL modelling requests returned `invalidContent`.
Successful human picture matching on that firmware remains unverified.

The automated tests cover the modelling sequence, authenticated image retrieval,
redirect rejection, result paging and cleanup. They use synthetic responses.
No recorder settings or plate lists were changed during these checks.
