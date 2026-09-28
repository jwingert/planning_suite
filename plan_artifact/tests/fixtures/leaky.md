# Leaky plan

Preamble text before any task.

```text
### Task 9: inside a fence before any task (not a task)
```

## Some header section

- a list item

---

### Task 1: First

Body of task 1.

````markdown
```python
### Task 7: seen as a task by task_brief (fence parity flipped by the inner fence)
```
````

Trailing text that task_brief now files under task 7.

### Task 2.5: Half step

Text of 2.5 (task_brief prints it for task 2).

~~~bash
### Task 3: inside a tilde fence (task_brief still sees a heading)
~~~

## Notes between tasks

This leaks into the previous brief.

### Task 2: Second

**Why:** second
Body 2 with a `code span` and trailing spaces   
	tab-indented line

###	Task 10: tab after the hashes

#### Task 1 again as a subheading

task 1's brief resumes here.

### Task 1b: suffix on the number

##Task 4: no space after the hashes (not a heading for task_brief)

### task 5: lowercase (not a task heading)

### Task 12: Last

Unicode: café · → ✓ — 日本語

```bash
git add x.py
```

## Self-review notes

Trailing text after the last task.
