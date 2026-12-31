# Internship Documents · OP V4

Generate Word documents for approved interns. The program links each candidate to a role by job_id. It does not select candidates or send emails.

## Run on a Mac (Python 3.10 or later)

Open Terminal in the extracted OP-V4 folder. On first use, run

    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install -r requirements.txt
    python app.py

Open http://127.0.0.1:5050 in your browser. Stop with Control+C.
To run again, activate the same environment and run python app.py.
On Windows, create the environment with py -m venv .venv and activate with .venv\Scripts\activate.bat in Command Prompt.

## First demonstration

1. Open Company profile, click **Use sample profile**, then **Save profile**. The example company and all sample records are fictional.
2. In New batch, select samples/Candidates.xlsx and samples/Jobs.xlsx. Keep template3.docx (internship offer letter) selected.
3. Click **Continue to mapping**. The sample matches every field. Check the company name and select **Generate documents**. Expect 10 letters. Check I101 for Mina Tan, Data Analyst Intern, SGD 1500 per month.
4. Download a single DOCX, selected documents or the entire ZIP. When all rows are Generated, the updated Excel button is hidden.
5. Save downloads before clearing a batch. To test the Excel download, follow the mixed example below.

## Error and retry demonstration

Use Candidates_mixed.xlsx with Jobs.xlsx and the offer template. Expect 6 generated, 3 errors and 1 skipped. The last row simulates a prior run. It stays Generated in Excel.
In the downloaded copy, set B8 to J01, H9 to 1400 and F10 to 2027-07-30. Save and upload with the same jobs. Expect 3 generated and 7 skipped. Error details are cleared for corrected rows.

## Reuse and settings

- Download a built-in template in Template library, edit it in Word and save under a different filename. Add it to the library, then select it in New batch. Remove deletes a custom template and its field mapping. Built-in templates are read-only in the UI. The two legacy contracts retain the original test_id placeholder. The samples include that field.
- Use exact, case-sensitive tags such as `~<intern_full_name|\`. A tag can use a candidate column, job column or saved company field. If a name appears in two lists, choose a source. Typed overrides and blank choices apply to this batch only. For a one-time template choose the last dropdown option.
- Save profile changes before continuing to mapping. Saving a profile or adding a template keeps the panels open and preserves selected spreadsheets. A batch uses the profile snapshot from upload. Test profile reuse by changing the company name, saving and generating from the fresh Candidates.xlsx again.
- XLSX or UTF-8 CSV, first sheet, headers in row 1, values only. Keep IDs as text. Candidate columns must include intern_id, intern_full_name and job_id. Each intern_id must be unique. Jobs require a unique job_id. Use real Excel dates or YYYY-MM-DD. Use simple flat lists without embedded objects. Total request limit is 20 MB.
- The downloaded copy uses generation_status, generated_at (local time with offset), error_reason, file_name and template_used. To regenerate one changed row, set its status to Pending. The checkbox reruns all Generated rows, even across templates. Use separate copies for different document types. The program does not synchronize across computers or change your input file.
- Run locally on a trusted computer with trusted files. No login or SQL service. Only the company profile, library templates and source mappings are saved by the app under local/. Do not add populated letters to the library or distribute that folder. Input rows and generated documents are held in process memory. Clear the current batch after downloading, or stop the process to clear all batches. Batches expire after one hour and are removed on the next request. Manage downloads separately.
- Run python -m unittest -v to test in a temporary settings directory.

## V4 · Database and results

- Company profile is optional. Missing profile fields appear blank in letters. Review before use. Use sample profile and Clear all only edit the form. Reload to discard unsaved changes. Save profile commits the form, including blank values.
- Mapping still opens after upload. Reload Results or reopen the same address in the same browser session and click Results for the latest completed batch. Results expire one hour after upload, on Clear batch or when Python stops.
- For optional reuse, on Home choose Candidates.xlsx and Jobs.xlsx, check Save this file to Database for each file and set its password (12 or more characters) in the dialog. Wait for Saved to Database on each card. Reload Home and click Use saved list on each card with its original password. The × button clears only the current selection. Manage saved copies and view timestamps in Database. Choose by filename in the Home popup or the Database dropdown. A new filename creates a separate list. On Home, saving the same filename requires the original password and replacement confirmation. In Database use Save new list for a unique name or Replace selected to update only the selected file. Filenames are visible without a password. Avoid personal details in names. Older copies without filenames appear as Legacy entries.
- Each list has one AES-GCM encrypted copy in browser IndexedDB. Use the same browser profile and exact address, including port. Copies survive app restarts in regular browsing. There is no password recovery. Clearing site data or Remove removes saved copies. Clear batch does not delete them.
- To keep statuses, choose the downloaded updated Excel under Candidate list and click Replace selected. Use, Replace and Remove require the original password for that list. Replacement keeps the same password. There is no automatic sync.
- Use a trusted private device. Other people using the same browser session can see loaded files and active results. Company settings, custom templates, saved mappings and downloads are not encrypted by this feature. Keep local/ private. Do not expose this app on a network.

## Repeat confirmation

For matching candidate and job data, the app compares the last run that generated at least one document with the current template contents, saved company profile at upload, and field mapping overrides including typed values. Only changed categories appear in the confirmation. Automatic field changes caused solely by the profile or template are not listed as mapping edits. Cancel preserves the last comparison and the current form.

Changes to either list suppress the history prompt. Row order, filenames and candidate status columns are ignored. Saved lists and direct uploads share the same check. The Excel skip rules and explicit Regenerate confirmation still apply.

The same browser profile and site address remember up to 500 list combinations using fingerprints, without raw values in the history. Prior V4 records with only a template fingerprint allow template comparison only until the next successful run. Clear batch preserves history. Clearing site data removes history and saved lists. With storage blocked, history lasts only on the open page. Saved spreadsheets are not automatically overwritten.
