// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package tools

import (
	"encoding/json"
	"os"
	"regexp"
	"testing"

	"github.com/mark3labs/mcp-go/server"
	"github.com/openMF/mcp-mifosx/go/adapter"
)

// TestNoToolDescriptionMatchesAForbiddenPattern checks every registered tool
// against contract/tool_descriptions.json: the model reads each description on
// every call, so they must not carry test notes or orders for the model.
func TestNoToolDescriptionMatchesAForbiddenPattern(t *testing.T) {
	raw, err := os.ReadFile("../../contract/tool_descriptions.json")
	if err != nil {
		t.Fatal(err)
	}
	var contract struct {
		ForbiddenPatterns []struct {
			Pattern string `json:"pattern"`
		} `json:"forbidden_patterns"`
	}
	if err := json.Unmarshal(raw, &contract); err != nil {
		t.Fatal(err)
	}
	var patterns []*regexp.Regexp
	for _, p := range contract.ForbiddenPatterns {
		patterns = append(patterns, regexp.MustCompile("(?i)"+p.Pattern))
	}

	r := &Registry{Server: server.NewMCPServer("test", "0.0.1"), Fineract: &adapter.FineractClient{}}
	r.RegisterAllTools()
	tools := r.Server.ListTools()
	if len(tools) == 0 {
		t.Fatal("no tools registered")
	}
	// Walk the served tools, not ToolDefs, so tools added straight to the server (bulk_*) are checked too.
	for name, st := range tools {
		texts := map[string]string{name: st.Tool.Description}
		for param, schema := range st.Tool.InputSchema.Properties {
			if s, ok := schema.(map[string]any); ok {
				if d, ok := s["description"].(string); ok {
					texts[name+"."+param] = d
				}
			}
		}
		for where, text := range texts {
			for _, p := range patterns {
				if p.MatchString(text) {
					t.Errorf("%s: description matches forbidden pattern %q", where, p.String())
				}
			}
		}
	}
}
