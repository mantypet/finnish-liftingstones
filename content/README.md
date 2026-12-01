# Writing for the site

The longer texts of the website are the Markdown files in this folder. The
build turns them into pages, so you never edit HTML.

| File | Where it shows |
| --- | --- |
| `fi/home.md` | Opening text of the front page, above the map |
| `fi/about.md` | The whole *Tietoa* page |
| `fi/tradition.md` | The *Perinne* / *Tradition* page: what the sources say about the custom |
| `en/source-analysis.md` | The *Lähdeanalyysi* / *Source analysis* page, a working report kept in English |
| `fi/stones/<stone_id>.md` | A longer text on that stone's page, e.g. `fi/stones/perho1.md` |
| `fi/people/<person_id>.md` | A longer text on that person's page |

Stone and person files are optional: create one when you have something to
say. The id is the last part of the page address (`/fi/kivi/perho1/`) and the
first column of `data/csv/stone.csv` or `person.csv`. In these texts start
headings from `##`, because the page already has its main heading.

Names, weights, stories, excerpts and other facts are not here. They stay in
`data/csv/`, where each one is tied to its source.

## Languages

Each language has its own folder with the same file names: `fi/`, `en/`, and
later `sv/`. Finnish comes first. If a text has no file in another language,
that language shows the Finnish text, so you can write in Finnish and translate
later, or not at all.

The source analysis is the one text written in English only. Until it has a
Finnish file (`fi/source-analysis.md`), the Finnish site shows the English text
with a note saying so.

## How to edit

1. Open the file on GitHub and press the pencil (*Edit this file*). For a new
   file use *Add file → Create new file* and type the whole path, such as
   `content/fi/stones/perho1.md`.
2. Write. The *Preview* tab shows roughly how it will look.
3. Press *Commit changes…*, choose *Create a new branch for this commit and
   start a pull request*, and give the branch a name such as
   `content/about-page`. One branch per piece of writing.
4. On the pull request, wait for the **build** check. Green means the site
   builds with your text. Red means something needs fixing: open *Details* and
   read the last lines, which name the file and the problem.
5. Merge the pull request. The live site updates in a couple of minutes.

More edits to the same piece: open the file on your branch and commit again to
that branch. The pull request picks them up.

## Markdown in short

```markdown
## A heading

A paragraph. *Italic*, **bold**, a [link](https://example.org/).

- a list item
- another

> A quotation.

Text with a footnote.[^1]

[^1]: The footnote itself.
```

## Links inside the site

| To | Write |
| --- | --- |
| A stone | `[Jylhän väkikivi](kivi:perho2)` |
| A person | `[Tomas](henkilo:tomas_masabacka)` |
| A source | `[Budkavlen 1929](lahde:budkavlen01011929)` |
| Any other page or file | `[kaikki kivet](/fi/kivet/)`, `[CSV](/download/csv.zip)` |

`kivi:`, `henkilo:` and `lahde:` links lead to the page in the reader's
language (`stone:`, `person:` and `source:` work too). A link that starts with
`/` is counted from the front of the site. The build fails if any of these
points at something that does not exist. They do not work in GitHub's preview.

## Private stones

Never write the coordinates, farm or house of a stone that is on private land,
or whose access is not yet known. The build stops if it finds such a stone's
exact coordinates in a text, but it cannot recognise a farm name or a
description of the way there.
