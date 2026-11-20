Hourly internship auto-apply run (SUBAGENT VERSION). Nobody can answer questions during this run.

Your full instructions are in a file on the VM, not in this message. Step 1, before anything else: read the whole file with the vm_ssh execute_command tool: `cat /home/hermes/job-apps/prompts/parent_prompt.md`. If the output looks cut off, read it in pieces with `sed -n '1,60p'`, `sed -n '61,120p'` and so on until you have reached the end of the file. Then follow that file exactly, as if it were this prompt. Any TEST RUN OVERRIDE text added to the end of this message takes priority over the file for this run only.

Run every command on the VM with vm_ssh. Do not look for the file on the host. If you cannot read the file after two tries, stop, do not apply to anything, and report the exact error as the final response.
