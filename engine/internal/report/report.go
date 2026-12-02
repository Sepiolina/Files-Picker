// Package report writes two CSV files describing a run:
//
//	<base>_files.csv  every exported file and which names it matched
//	<base>_names.csv  every name and how many files it found (0 = not found)
//
// Files start with a UTF-8 BOM so Excel opens them with the right encoding.
package report

import (
	"context"
	"encoding/csv"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"filepicker/engine/internal/names"
	"filepicker/engine/internal/scan"
)

// Counts returns how many files each name matched.
func Counts(files []scan.File, set *names.Set) []int {
	counts := make([]int, len(set.Names))
	for _, f := range files {
		for _, i := range f.Matched {
			counts[i]++
		}
	}
	return counts
}

func Write(base string, files []scan.File, set *names.Set) ([]string, error) {
	filesPath := base + "_files.csv"
	f, err := os.Create(filesPath)
	if err != nil {
		return nil, err
	}
	err = writeFilesCSV(context.Background(), f, files, set)
	closeErr := f.Close()
	if err != nil {
		return nil, err
	}
	if closeErr != nil {
		return nil, closeErr
	}

	namesPath := base + "_names.csv"
	counts := Counts(files, set)
	err = writeCSV(namesPath, []string{"name", "files_found", "found", "duplicate_spellings"},
		func(add func(...string)) {
			for i, n := range set.Names {
				found := "yes"
				if counts[i] == 0 {
					found = "NO"
				}
				dups := ""
				if len(n.Spellings) > 1 {
					dups = strings.Join(n.Spellings, " | ")
				}
				add(n.Text, strconv.Itoa(counts[i]), found, dups)
			}
		})
	if err != nil {
		return nil, err
	}
	return []string{filesPath, namesPath}, nil
}

// WriteFileList saves the matches from a scan, regardless of the preview limit.
func WriteFileList(ctx context.Context, path string, files []scan.File, set *names.Set) error {
	f, err := os.CreateTemp(filepath.Dir(path), ".file-list-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())

	err = writeFilesCSV(ctx, f, files, set)
	closeErr := f.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	return os.Rename(f.Name(), path)
}

func writeFilesCSV(ctx context.Context, dst io.Writer, files []scan.File, set *names.Set) error {
	join := func(idx []int) string {
		parts := make([]string, len(idx))
		for i, n := range idx {
			parts[i] = set.Names[n].Text
		}
		return strings.Join(parts, " | ")
	}
	header := []string{"relative_path", "size_bytes", "matched_names", "assigned_to"}
	return writeRows(dst, header, func(w *csv.Writer) error {
		for _, file := range files {
			if err := ctx.Err(); err != nil {
				return err
			}
			if err := w.Write([]string{file.Rel, strconv.FormatInt(file.Size, 10), join(file.Matched), join(file.Assigned)}); err != nil {
				return err
			}
		}
		return nil
	})
}

func writeCSV(path string, header []string, rows func(add func(...string))) error {
	f, err := os.Create(path)
	if err != nil {
		return err
	}
	defer f.Close()
	return writeRows(f, header, func(w *csv.Writer) error {
		rows(func(cells ...string) { w.Write(cells) })
		return nil
	})
}

func writeRows(dst io.Writer, header []string, rows func(*csv.Writer) error) error {
	if _, err := io.WriteString(dst, "\uFEFF"); err != nil {
		return err
	}
	w := csv.NewWriter(dst)
	if err := w.Write(header); err != nil {
		return err
	}
	if err := rows(w); err != nil {
		return err
	}
	w.Flush()
	return w.Error()
}
