// Copyright since 2025 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.

//! Checks what the write tools send against `contract/fineract/write_contract.json`: the fields
//! Fineract accepts and requires, and the ids that only the user can choose. The Python runner is
//! `python/tests/test_fineract_contract.py`.
//!
//! Each tool gets its arguments as JSON, the way an agent sends them, and talks to a local stand-in.
//! Deposits, withdrawals and repayments are not in the list yet: they still guess a payment type.

use axum::{body::Bytes, http::{Method, Uri}, Json, Router};
use mcp_rust_mifosx::{adapter::FineractAdapter, domains::{accounting, bulk, charges, clients, loans, savings}};
use rmcp::{model::CallToolResult, ErrorData};
use serde::de::DeserializeOwned;
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};

const CONTRACT: &str = include_str!("../../contract/fineract/write_contract.json");

struct Scenario {
    tool: &'static str,
    operation: &'static str,
    args: Value,
    /// Ids that are different in every tenant: (argument of the tool, field in the payload).
    tenant_ids: &'static [(&'static str, &'static str)],
}

fn scenarios() -> Vec<Scenario> {
    let line = json!([{"gl_account_id": 12, "amount": 50.0}]);
    let charge = |applies_to: i64, time_type: i64| json!({
        "name": "Fee", "amount": 15.0, "currency_code": "USD", "charge_applies_to": applies_to,
        "charge_time_type": time_type, "charge_calculation_type": 1
    });
    let mut annual = charge(2, 6);
    annual["fee_on_month_day"] = json!("15 January");
    vec![
        Scenario { tool: "create_charge", operation: "charge.create", args: charge(1, 2), tenant_ids: &[] },
        Scenario { tool: "create_charge", operation: "charge.create", args: annual, tenant_ids: &[] },
        Scenario { tool: "close_client", operation: "client.close",
            args: json!({"client_id": 5, "closure_reason_id": 41}), tenant_ids: &[("closure_reason_id", "closureReasonId")] },
        Scenario { tool: "apply_client_charge", operation: "client.add_charge",
            args: json!({"client_id": 4, "amount": 15.0, "charge_id": 9}), tenant_ids: &[("charge_id", "chargeId")] },
        Scenario { tool: "apply_late_fee", operation: "loan.add_charge",
            args: json!({"loan_id": 3, "amount_exactly_from_user_prompt": 15.0, "charge_id": 5}), tenant_ids: &[("charge_id", "chargeId")] },
        Scenario { tool: "apply_savings_charge", operation: "savings.add_charge",
            args: json!({"account_id": 8, "amount_exactly_from_user_prompt": 15.0, "charge_id": 7}), tenant_ids: &[("charge_id", "chargeId")] },
        Scenario { tool: "close_savings_account", operation: "savings.close", args: json!({"account_id": 8}), tenant_ids: &[] },
        Scenario { tool: "bulk_close_accounts", operation: "savings.close",
            args: json!({"closures": [{"savings_id": 8, "closure_reason_id": 41}]}), tenant_ids: &[] },
        Scenario { tool: "create_journal_entry", operation: "journal_entry.create",
            args: json!({"office_id": 1, "date": "17 December 2026", "currency_code": "USD", "credits": line, "debits": line}), tenant_ids: &[] },
    ]
}

async fn call(adapter: &FineractAdapter, tool: &str, args: Value) -> Result<CallToolResult, ErrorData> {
    fn req<T: DeserializeOwned>(args: Value) -> T { serde_json::from_value(args).unwrap() }
    match tool {
        "create_charge" => charges::create_charge(adapter, req(args)).await,
        "close_client" => clients::close_client(adapter, req(args)).await,
        "apply_client_charge" => clients::apply_client_charge(adapter, req(args)).await,
        "apply_late_fee" => loans::apply_late_fee(adapter, req(args)).await,
        "apply_savings_charge" => savings::apply_savings_charge(adapter, req(args)).await,
        "close_savings_account" => savings::close_savings_account(adapter, req(args)).await,
        "bulk_close_accounts" => bulk::bulk_close_accounts(adapter, req(args)).await,
        "create_journal_entry" => accounting::create_journal_entry(adapter, req(args)).await,
        _ => panic!("no such tool: {tool}"),
    }
}

/// Answers the look-ups of the tools.
fn answer(uri: &Uri) -> Value {
    let due = json!({"value": "Specified due date"});
    match uri.path() {
        "/charges" => json!([
            {"id": 5, "name": "Late payment fee", "active": true, "chargeAppliesTo": {"value": "Loan"}, "chargeTimeType": due},
            {"id": 6, "name": "Old fee", "active": false, "chargeAppliesTo": {"value": "Loan"}, "chargeTimeType": due},
            {"id": 7, "name": "Statement fee", "active": true, "chargeAppliesTo": {"value": "Savings"}, "chargeTimeType": due},
            {"id": 9, "name": "Membership fee", "active": true, "chargeAppliesTo": {"value": "Client"}, "chargeTimeType": due}
        ]),
        "/clients/template" => json!({"narrations": [{"id": 41, "name": "Moved away"}]}),
        _ => json!({"resourceId": 1}),
    }
}

/// Runs the tool. Returns what it wrote, as (method, endpoint, payload), and what it answered.
async fn run(tool: &str, args: Value) -> (Vec<(String, String, Value)>, Result<CallToolResult, ErrorData>) {
    let posts: Arc<Mutex<Vec<(String, String, Value)>>> = Arc::default();
    let log = posts.clone();
    let app = Router::new().fallback(move |method: Method, uri: Uri, body: Bytes| {
        let log = log.clone();
        async move {
            if method == Method::GET { return Json(answer(&uri)); }
            log.lock().unwrap().push((method.to_string(), uri.to_string(), serde_json::from_slice(&body).unwrap()));
            Json(json!({"resourceId": 1}))
        }
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });

    // The adapter takes its address from the environment, which all tests of this file share.
    static ENVIRONMENT: Mutex<()> = Mutex::new(());
    let adapter = {
        let _one_at_a_time = ENVIRONMENT.lock().unwrap();
        std::env::set_var("MIFOSX_BASE_URL", format!("http://{address}"));
        std::env::set_var("MIFOSX_USERNAME", "mifos");
        std::env::set_var("MIFOSX_PASSWORD", "password");
        FineractAdapter::new().unwrap()
    };
    let result = call(&adapter, tool, args).await;
    let posts = posts.lock().unwrap().clone();
    (posts, result)
}

fn names(list: &Value) -> Vec<&str> {
    list.as_array().into_iter().flatten().filter_map(Value::as_str).collect()
}

fn missing(payload: &Value, name: &str) -> bool {
    payload[name].is_null() || payload[name].as_str().is_some_and(|s| s.trim().is_empty())
}

fn applies(condition: &Value, payload: &Value) -> bool {
    condition.as_object().unwrap().iter()
        .all(|(name, value)| if value == true { !missing(payload, name) && payload[name] != false } else { payload[name] == *value })
}

/// Everything Fineract would reject in this request, and every id the user didn't choose.
fn violations(operation: &str, method: &str, endpoint: &str, payload: &Value, chosen: &[(&str, Value)]) -> Vec<String> {
    let contract: Value = serde_json::from_str(CONTRACT).unwrap();
    let rules = &contract["operations"][operation];
    assert!(rules.is_object(), "{operation} is not in the contract");
    let mut problems = Vec::new();

    if rules["method"] != method {
        problems.push(format!("sent {method}, Fineract wants {}", rules["method"].as_str().unwrap_or_default()));
    }
    let endpoint = endpoint.trim_start_matches('/');
    let (path, command) = endpoint.split_once("?command=").unwrap_or((endpoint, ""));
    let path: Vec<&str> = path.split('/').map(|part| if part.parse::<i64>().is_ok() { "{id}" } else { part }).collect();
    if rules["path"] != path.join("/") || rules["command"].as_str().unwrap_or_default() != command {
        problems.push(format!("posted to {endpoint}"));
    }

    let allowed = names(&rules["allowed"]);
    for name in payload.as_object().unwrap().keys().filter(|name| !allowed.contains(&name.as_str())) {
        problems.push(format!("{name} is not accepted"));
    }

    let mut required = names(&rules["required"]);
    for rule in rules["required_when"].as_array().into_iter().flatten().filter(|rule| applies(&rule["if"], payload)) {
        required.extend(names(&rule["then"]));
    }
    for name in required.into_iter().filter(|name| missing(payload, name)) {
        problems.push(format!("{name} is required"));
    }
    for (list, fields) in rules["required_in_each"].as_object().into_iter().flatten() {
        for item in payload[list].as_array().into_iter().flatten() {
            for name in names(fields).into_iter().filter(|name| missing(item, name)) {
                problems.push(format!("{list}: {name} is required"));
            }
        }
    }

    for rule in rules["one_of_when"].as_array().into_iter().flatten().filter(|rule| applies(&rule["if"], payload)) {
        let name = rule["field"].as_str().unwrap();
        if !payload[name].is_null() && !rule["in"].as_array().unwrap().contains(&payload[name]) {
            problems.push(format!("{name} can't be {} here", payload[name]));
        }
    }

    for name in names(&rules["tenant_ids"]) {
        let wanted = chosen.iter().find(|(field, _)| *field == name).map_or(Value::Null, |(_, id)| id.clone());
        if payload[name] != wanted {
            problems.push(format!("{name} is {}, the user chose {wanted}", payload[name]));
        }
    }
    problems
}

#[tokio::test]
async fn the_write_tools_send_what_fineract_accepts() {
    let mut problems = Vec::new();
    for Scenario { tool, operation, args, tenant_ids } in scenarios() {
        let chosen: Vec<_> = tenant_ids.iter().map(|(arg, field)| (*field, args[*arg].clone())).collect();
        let (posts, result) = run(tool, args).await;
        assert_eq!(posts.len(), 1, "{tool} sent {posts:?} and answered {result:?}");
        let (method, endpoint, payload) = &posts[0];
        problems.extend(violations(operation, method, endpoint, payload, &chosen).into_iter().map(|problem| format!("{tool}: {problem}")));
    }
    assert!(problems.is_empty(), "\n{}", problems.join("\n"));
}

#[tokio::test]
async fn an_id_the_user_did_not_choose_is_asked_for() {
    let mut guessed = Vec::new();
    for Scenario { tool, mut args, tenant_ids, .. } in scenarios() {
        let Some((arg, _)) = tenant_ids.first() else { continue };
        args.as_object_mut().unwrap().remove(*arg);
        match run(tool, args).await {
            (posts, Err(error)) if posts.is_empty() => {
                assert!(error.message.contains(arg) && error.message.contains("(ID: "), "{tool}: {}", error.message)
            }
            (posts, _) => guessed.push(format!("{tool} sent {posts:?}")),
        }
    }
    assert!(guessed.is_empty(), "\n{}", guessed.join("\n"));
}

#[tokio::test]
async fn only_the_charges_that_fit_are_offered() {
    let (_, result) = run("apply_late_fee", json!({"loan_id": 3, "amount_exactly_from_user_prompt": 15.0})).await;
    assert!(result.unwrap_err().message.ends_with("Ask the user which charge to use: Late payment fee (ID: 5)"));
}

#[tokio::test]
async fn a_journal_entry_without_a_currency_is_not_sent() {
    let line = json!([{"gl_account_id": 12, "amount": 50.0}]);
    let entry = json!({"office_id": 1, "date": "17 December 2026", "currency_code": "  ", "credits": line, "debits": line});
    let (posts, result) = run("create_journal_entry", entry).await;
    assert!(posts.is_empty(), "{posts:?}");
    assert!(result.unwrap_err().message.contains("currency_code is required"));
}
