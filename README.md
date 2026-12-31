# Internship Documents · OP V3

Generate Word documents for approved interns. The program links each candidate to a role by job_id. It does not select candidates or send emails.

## Run on a Mac (Python 3.10 or later)

Open Terminal in the extracted OP-V3 folder. On first use, run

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
4. Download a single DOCX, selected documents or the entire ZIP. Download updated Excel separately. This records every generated document, even if you download only some.
5. Save downloads before clearing a batch. Upload the updated Excel with Jobs.xlsx. Leave Regenerate unchecked. Expect 10 skipped and no new files.

## Error and retry demonstration

Use Candidates_mixed.xlsx with Jobs.xlsx and the offer template. Expect 6 generated, 3 errors and 1 skipped. The last row simulates a prior run. It stays Generated in Excel.
In the downloaded copy, set B8 to J01, H9 to 1400 and F10 to 2027-07-30. Save and upload with the same jobs. Expect 3 generated and 7 skipped. Error details are cleared for corrected rows.

## Reuse and settings

- Download a built-in template in Template library, edit it in Word and save under a different filename. Add it to the library, then select it in New batch. Remove deletes a custom template and its field mapping. Built-in templates are read-only in the UI. The two legacy contracts retain the original test_id placeholder. The samples include that field.
- Use exact, case-sensitive tags such as `~<intern_full_name|\`. A tag can use a candidate column, job column or saved company field. If a name appears in two lists, choose a source. Typed overrides and blank choices apply to this batch only. For a one-time template choose the last dropdown option.
- Save profile or library changes before choosing files. Upload again after changes. A batch uses the profile snapshot from upload. Test profile reuse by changing the company name, saving and generating from the fresh Candidates.xlsx again.
- XLSX or UTF-8 CSV, first sheet, headers in row 1, values only. Keep IDs as text. Candidate columns must include intern_id, intern_full_name and job_id. Each intern_id must be unique. Jobs require a unique job_id. Use real Excel dates or YYYY-MM-DD. Use simple flat lists without embedded objects. Total request limit is 20 MB.
- The downloaded copy uses generation_status, generated_at (local time with offset), error_reason, file_name and template_used. To regenerate one changed row, set its status to Pending. The checkbox reruns all Generated rows, even across templates. Use separate copies for different document types. The program does not synchronize across computers or change your input file.
- Run locally on a trusted computer with trusted files. No login or SQL service. Only the company profile, library templates and source mappings are saved by the app under local/. Do not add populated letters to the library or distribute that folder. Input rows and generated documents are held in process memory. Clear the current batch after downloading, or stop the process to clear all batches. Batches expire after one hour and are removed on the next request. Manage downloads separately.
- Run python -m unittest -v to test in a temporary settings directory.
