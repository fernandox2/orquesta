package invoice

import (
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"strings"
	"testing"
)

func TestAcceptanceSubtotalAddsPriceTimesQuantity(t *testing.T) {
	items := []Item{{"pen", 150, 2}, {"book", 1200, 1}}
	if got := Subtotal(items); got != 1500 {
		t.Fatalf("Subtotal = %d, want 1500", got)
	}
	if got := Subtotal(nil); got != 0 {
		t.Fatalf("Subtotal(nil) = %d, want 0", got)
	}
}

func TestAcceptanceTotalIsGone(t *testing.T) {
	packages, err := parser.ParseDir(token.NewFileSet(), ".", func(info os.FileInfo) bool {
		return !strings.HasSuffix(info.Name(), "_test.go")
	}, 0)
	if err != nil {
		t.Fatal(err)
	}
	for _, pkg := range packages {
		for _, file := range pkg.Files {
			for _, decl := range file.Decls {
				if fn, ok := decl.(*ast.FuncDecl); ok && fn.Recv == nil && fn.Name.Name == "Total" {
					t.Fatal("Total is still declared")
				}
			}
		}
	}
}

func TestAcceptanceReadmeUsesNewName(t *testing.T) {
	data, err := os.ReadFile("../README.md")
	if err != nil {
		t.Fatal(err)
	}
	readme := string(data)
	if !strings.Contains(readme, "invoice.Subtotal") {
		t.Fatal("README does not mention invoice.Subtotal")
	}
	if strings.Contains(readme, "invoice.Total") {
		t.Fatal("README still mentions invoice.Total")
	}
}
