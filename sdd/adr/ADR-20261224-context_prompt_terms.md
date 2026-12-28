# ADR-20261224-context_prompt_terms: The prompt of an utterance gets the rare terms of the last reply of the agent

- SDD template version: 2
- ADL entry: `20261227-02` in [ADL.md](../ADL.md)
- Name: Nestor
- Commit: 35dcf345bfcb
- Status: Accepted

## Context

The voice client gives VOCABULARY_PROMPT to the audio service as the prompt of each utterance (REQ-022). VOCABULARY_PROMPT is a fixed list of development terms and product names. A person chose the list by hand. The list does not change with the conversation.

The user often speaks about the last reply of the agent. The next utterance then holds names, file names, code identifiers and technical terms of that reply. Whisper often writes such terms wrong. A term in the prompt makes a correct transcription more probable.

Whisper accepts a prompt of a maximum of 224 tokens. The end of the prompt has the most effect. A long prompt increases the risk of made-up text: Whisper copies terms of the prompt into the transcription, mostly on short or silent clips. The echo check of REQ-161, case 5, finds this risk only for the terms of VOCABULARY_PROMPT.

A measurement on 233 pairs of an agent reply and the next voice prompt gives these results:

- With CONTEXT_SCORE_MIN 1, a reply gives 3.1 terms on average. The limit of 10 terms seldom applies.
- A minimum of 1.5 loses 60% of the rare terms that the user repeats. A minimum of 0.5 adds mostly common words.
- The user repeats 5% of the terms with a score from 1 to 2, e.g. Whisper, SSH, Android, NUC.
- The user repeats almost no term with a code shape. A spoken reply seldom holds code identifiers.
- The measurement finds only repeated words. It does not find a term that Whisper wrote wrong.

A second measurement on the recordings of the voice client gives these results:

- 198 pairs of a reply and the next utterance hold 2 utterances with a wrong term of the last reply.
- A new transcription of 60 accepted clips with the context terms corrects these 3 words. It breaks no word and gives no echo.
- The corrected terms have the scores 1.1 and 1.9.
- A new transcription of 150 short or noisy dropped clips with the context terms gives no echo of a context term.
- On these clips, a different prompt changes the made-up text of Whisper. The result of the checks of REQ-161 changes for 2 clips. No prompt term causes the change.

## Decision

The voice client adds the rare terms of the last reply of the agent to the prompt of each utterance.

- The source is the text of the last reply of the agent in the current chat, before the speech filters. A new chat has no source. Without a source, the prompt is VOCABULARY_PROMPT only.
- The voice client gives each word of the source a score. The score is the sum of these values:
  - Rarity: 4 minus the Zipf frequency of the word, a minimum of 0. The Zipf frequency is the higher value of the word frequency lists of SUPPORTED_LANGUAGES.
  - Code shape: 2 for an underscore or camel case. 2 for a dot, a slash, or digits together with letters.
  - Name shape: 1 for an acronym. Else 1 for a capital letter at the start of a word in the middle of a sentence.
- The voice client ignores words with less than 3 characters, numbers and the terms of VOCABULARY_PROMPT. It removes duplicates.
- The voice client keeps the terms with a score of CONTEXT_SCORE_MIN (1) or more. It keeps a maximum of CONTEXT_TERMS_MAX (10) terms with the highest scores. The count of terms changes with each reply.
- The prompt is VOCABULARY_PROMPT, then the context terms. The term with the highest score is the last term.
- The echo check of REQ-161, case 5, applies to all terms of the prompt, also the context terms.
- A count of tokens with the tokenizer of Whisper is out of scope. It needs a dependency on the tokenizer in the voice client.
- A keyword list that the agent writes with each reply is out of scope. It changes the output of the agent.

## Consequences

- Terms of the last reply get a correct transcription more often.
- The voice client needs a word frequency list for each language of SUPPORTED_LANGUAGES, e.g. the Python package `wordfreq`.
- The configuration gets the values CONTEXT_TERMS_MAX and CONTEXT_SCORE_MIN. The total prompt must stay below 224 tokens of Whisper.
- Each term of the prompt can increase the risk of made-up text. The measurements show no echo of a context term. The extended echo check of REQ-161 stays as a protection.
- The prompt changes after each reply. The same audio can give a different text after a different reply.
- The SRS (REQ-022, REQ-161), the DESIGN and the tests must change before the status becomes `Accepted`.
