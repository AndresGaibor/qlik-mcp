---
title: "Using metadata in knowledge bases"
source_url: https://help.qlik.com/en-US/cloud-services/Subsystems/Hub/Content/Sense_Hub/QlikAnswers/KnowledgeBases/using-metadata-knowledge-bases.htm
guide: "Qlik Cloud"
product: "Qlik Cloud"
version: ""
last_updated: "2026-12-11"
breadcrumbs: ["Qlik Cloud", "Analyzing data", "Qlik Answers", "Working with knowledge bases"]
---

# Using metadata in knowledge bases

Add metadata to files in a knowledge base to give Qlik Answers more context, so it answers from the right files.

Knowledge bases often contain files that are almost identical. For example:

- Contracts that differ only by customer.
- Manuals that differ only by product model.
- Documentation that differs only by version.

Without more context, Qlik Answers can retrieve content from the wrong file and answer from the wrong scope.

Metadata solves this problem. When a question refers to a metadata value, Qlik Answers first limits the search to the files with that value. Only then does it retrieve content to answer the question.

## How metadata works

Each PDF and Word file in a knowledge base can have two types of metadata:

- **Predefined metadata**: Information that files already contain, which Qlik Answers captures when it indexes the file. Predefined metadata includes Created by, Created on, Updated, and Contributor. You cannot edit predefined metadata.
- **Custom metadata**: Information that you add to files. Custom metadata consists of categories and values. A category groups files by a shared detail, such as region or document type. A value distinguishes the files within the category, such as EMEA or contract. You define the categories and values.

When a user asks a question, Qlik Answers checks which metadata categories and values exist in the knowledge base. If the question refers to any of them, the Qlik Answers applies them as a filter before it searches the content.

If the filtered search does not find an answer, the agent adjusts the filter or the search and tries again, up to three times. If it still finds nothing, it never widens the search by itself. Instead, it asks the user whether to run a search without the filter.

Information note

Metadata filtering is only available for knowledge bases in tenants using the agentic Qlik Answers experience.

### Example: Insurance contracts

A knowledge base contains contracts from several customers. You add custom metadata to each file.

Custom metadata for insurance contracts

| File | customer | doc\_type | effective\_year |
| --- | --- | --- | --- |
| contract-acme-2025.pdf | Acme | contract | 2025 |
| contract-acme-2024.pdf | Acme | contract | 2024 |
| contract-qlik-2025.pdf | QlikCo | contract | 2025 |
| claims-qlik-2025.pdf | QlikCo | claims | 2025 |

A user asks, "What is Acme's 2025 coverage limit?" Qlik Answers filters on customer = Acme and effective\_year = 2025. It then answers only from contract-acme-2025.pdf.

If the user asks about a year that has no matching file, the agent asks whether to run a search without the filter.

## Including predefined metadata

Turn on predefined metadata to let Qlik Answers use the details that files already contain. You need permission to edit the knowledge base.

Predefined metadata is off by default. If a knowledge base was created before predefined metadata was available, Qlik Answers must index the files again to include it.

Do the following:

1. Open the knowledge base.
2. In Summary, under Predefined metadata, turn on Include.

To stop using predefined metadata, turn off Include.

## Applying custom metadata to files

Custom metadata can be added to individual files or multiple at once. You can only add metadata to files that are indexed. Apply metadata is unavailable while the knowledge base is indexing.

Information note

Applying metadata replaces all existing custom metadata on the selected files. This cannot be undone. To keep the metadata of a file, remove the file from the selection, edit the metadata of the individual file.

Do the following:

1. In Summary, select the files in the flat view.
2. Click Apply metadata.
3. Add a metadata category. Do one of the following:

   - Click Create new and enter a category name to add a new category.
   - Click Choose existing to select an existing category.
4. Under Value, add a value. Do one of the following:

   - For a new category, enter the value.
   - For an existing category, select an existing value or click Add new value and enter a value.
5. To add more categories, click Create new or Choose existing and add values.
6. Click Apply to <number> files.
7. If some of the files already have custom metadata, click Replace and apply.

## Editing metadata for single files

Edit the custom metadata of one file without changing other files.

Do the following:

1. In Summary, click ![More actions](../../_images/en-US/cloud-services/Subsystems/Hub/Content/Resources/Images/Icons/ic_more.svg) on the file.
2. Click Edit metadata.
3. Add, change, or remove categories and values. To remove a category and its value, click ![Remove metadata item](../../_images/en-US/cloud-services/Subsystems/Hub/Content/Resources/Images/Icons/ic_bin_outline_15x15.png).
4. Click Save.

## Viewing metadata in the flat view

The flat view shows a Metadata column for each file. The column displays the number of custom and predefined metadata entries, for example Custom: 2 • Predefined: 4.

Hover over or click the entry to see the metadata of the file. The popover lists the custom metadata under Custom metadata and the predefined metadata under Predefined metadata.

Flat view with the Metadata column and the metadata popover

![Source table showing the Metadata column and a popover that lists the custom and predefined metadata of a file.](../../_images/en-US/cloud-services/Subsystems/Hub/Content/Resources/Images/QlikAnswers/ui_kb-metadata.png "Click to view full size")

## Metadata limitations

Categories and their values have the following limitations:

- Predefined and custom metadata is only available with PDF and Word (DOC, DOCX) files.
- Category names must be unique within a file.
- You cannot use a name that is reserved for predefined metadata, such as createdBy.
- Category names cannot contain a period (.).
- A file can have a maximum of 10 categories and values.
- You can update a maximum of 500 files with custom metadata at the same time.

For information about indexing, see [*Indexing knowledge base data sources*](indexing-knowledge-bases.htm). For information about managing data sources, see [*Managing knowledge base data sources*](managing-knowledge-base-data-sources.htm).
