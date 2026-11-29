// Copyright since 2025 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.

use crate::adapter::FineractAdapter;
use rmcp::schemars;
use rmcp::{ErrorData as McpError, model::{CallToolResult, ContentBlock}};
use serde_json::json;

pub fn to_result(val: serde_json::Value) -> Result<CallToolResult, McpError> {
    Ok(CallToolResult::success(vec![ContentBlock::text(serde_json::to_string_pretty(&val).unwrap_or_default())]))
}

pub fn to_err(err: anyhow::Error) -> McpError {
    McpError::internal_error(err.to_string(), None)
}

#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct LoanIdReq { pub loan_id: i64 }
#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct ClientIdReq { pub client_id: i64 }

#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct LoanCollateralIdReq { pub loan_id: i64, pub collateral_id: i64 }
#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct CreateLoanCollateralReq {
    pub loan_id: i64,
    /// The collateral type code value ID (a value of the LoanCollateral code). If unsure, leave it out: when the loan allows exactly one type and it fits the description, that one is used; otherwise nothing is saved and the error lists the allowed types so you can ask the user. New types are never created.
    pub collateral_type_id: Option<i64>,
    pub value: Option<f64>,
    pub description: Option<String>,
}
#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct UpdateLoanCollateralReq { pub loan_id: i64, pub collateral_id: i64, pub value: Option<f64>, pub description: Option<String> }

#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct ClientCollateralIdReq { pub client_id: i64, pub collateral_id: i64 }
#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct CreateClientCollateralReq {
    pub client_id: i64,
    /// The collateral type ID from Collateral Management. If unsure, leave it out: when exactly one type is configured and it fits the description, that one is used; otherwise nothing is saved and the error lists the configured types so you can ask the user. New types are never created.
    pub collateral_type_id: Option<i64>,
    /// The monetary value of the collateral asset.
    pub value: Option<f64>,
    /// Number of units of this collateral (e.g. 1 for a single property). Defaults to 1.
    pub quantity: Option<i64>,
    /// Description of the collateral asset (e.g. "3-bedroom house on Main St").
    pub description: Option<String>,
}
#[derive(Debug, serde::Deserialize, schemars::JsonSchema)]
pub struct UpdateClientCollateralReq { pub client_id: i64, pub collateral_id: i64, pub value: Option<f64>, pub description: Option<String>, pub quantity: Option<i64> }


pub async fn list_loan_collaterals(adapter: &FineractAdapter, req: LoanIdReq) -> Result<CallToolResult, McpError> {
    let res = adapter.execute_get(&format!("loans/{}/collaterals", req.loan_id), None).await.map_err(to_err)?;
    to_result(res)
}

pub async fn get_loan_collateral(adapter: &FineractAdapter, req: LoanCollateralIdReq) -> Result<CallToolResult, McpError> {
    let res = adapter.execute_get(&format!("loans/{}/collaterals/{}", req.loan_id, req.collateral_id), None).await.map_err(to_err)?;
    to_result(res)
}

/// A collateral type the caller can choose from, as `(id, name)`.
pub type CollateralTypeOption = (i64, String);

/// The collateral types in a Fineract list (the loan template's `allowedCollateralTypes`,
/// or the `GET collateral-management` response). Entries without a numeric id are
/// skipped. `None` when the value is not a list at all.
pub fn collateral_type_options(types: Option<&serde_json::Value>) -> Option<Vec<CollateralTypeOption>> {
    let types = types?.as_array()?;
    Some(
        types
            .iter()
            .filter_map(|t| {
                let id = t.get("id")?.as_i64()?;
                let name = t.get("name").and_then(|n| n.as_str()).unwrap_or("").to_string();
                Some((id, name))
            })
            .collect(),
    )
}

/// True when the user's description names this collateral type, e.g. "3-bedroom house
/// on Main St" for the type "House". Case-insensitive, and only whole words count, so
/// "Car" is not found in "18-carat gold". A blank type name never matches.
fn description_names_type(description: &str, type_name: &str) -> bool {
    fn words(text: &str) -> Vec<String> {
        text.split(|c: char| !c.is_alphanumeric())
            .filter(|w| !w.is_empty())
            .map(str::to_lowercase)
            .collect()
    }
    let name = words(type_name);
    !name.is_empty() && words(description).windows(name.len()).any(|w| w == name.as_slice())
}

/// Picks the collateral type for a request that came without a `collateral_type_id`.
///
/// It only ever picks a type that already exists, and only when there is no doubt:
/// exactly one type is configured, and the description names it. Otherwise
/// it returns the message for the agent, listing the options so it can ask the user.
/// It never creates a type: collateral types and `LoanCollateral` code values are
/// tenant-wide configuration that an admin owns. `setup_hint` says where an admin adds
/// one, for when none are configured.
pub fn choose_collateral_type(
    options: &[CollateralTypeOption],
    description: Option<&str>,
    setup_hint: &str,
) -> Result<i64, String> {
    let listed = || options.iter().map(|(id, name)| format!("{name} (ID: {id})")).collect::<Vec<_>>().join(", ");
    match options {
        [] => Err(format!(
            "collateral_type_id is required, but no collateral types are configured. Nothing was saved. \
             An admin has to add one first ({setup_hint})."
        )),
        [(id, name)] => match description.map(str::trim).filter(|d| !d.is_empty()) {
            Some(d) if description_names_type(d, name) => Ok(*id),
            Some(d) => Err(format!(
                "collateral_type_id is required. Nothing was saved. The only configured collateral type is {}, \
                 which doesn't match \"{d}\". Ask the user whether to use it.",
                listed()
            )),
            None => Err(format!(
                "collateral_type_id is required. Nothing was saved. The only configured collateral type is {}, \
                 and no description was given to check it against. Ask the user whether to use it.",
                listed()
            )),
        },
        _ => Err(format!(
            "collateral_type_id is required. Nothing was saved. Ask the user which collateral type applies: {}.",
            listed()
        )),
    }
}

/// Tool error for a collateral request that can't go ahead: nothing has been posted.
fn not_saved(message: String) -> Result<CallToolResult, McpError> {
    Ok(CallToolResult::error(vec![ContentBlock::text(message)]))
}

pub async fn create_loan_collateral(adapter: &FineractAdapter, req: CreateLoanCollateralReq) -> Result<CallToolResult, McpError> {
    let ctype_id = match req.collateral_type_id {
        Some(id) => id,
        None => {
            let template = match adapter.execute_get(&format!("loans/{}/collaterals/template", req.loan_id), None).await {
                Ok(t) => t,
                Err(e) => return not_saved(format!(
                    "collateral_type_id is required, and the collateral types allowed for loan {} could not be loaded: {e}",
                    req.loan_id
                )),
            };
            let Some(options) = collateral_type_options(template.get("allowedCollateralTypes")) else {
                return not_saved(format!(
                    "collateral_type_id is required, and the loan collateral template has no allowedCollateralTypes list: {template}"
                ));
            };
            match choose_collateral_type(&options, req.description.as_deref(), "Admin > System > Manage Codes > LoanCollateral") {
                Ok(id) => id,
                Err(message) => return not_saved(message),
            }
        }
    };
    let mut payload = json!({ "collateralTypeId": ctype_id, "locale": "en" });
    if let Some(v) = req.value { payload["value"] = json!(v); }
    if let Some(d) = req.description { payload["description"] = json!(d); }
    
    let res = adapter.execute_post(&format!("loans/{}/collaterals", req.loan_id), &payload).await.map_err(to_err)?;
    to_result(res)
}

pub async fn update_loan_collateral(adapter: &FineractAdapter, req: UpdateLoanCollateralReq) -> Result<CallToolResult, McpError> {
    let existing = adapter.execute_get(&format!("loans/{}/collaterals/{}", req.loan_id, req.collateral_id), None).await.map_err(to_err)?;
    let ctype_id = existing.get("type")
        .and_then(|t| t.get("id"))
        .and_then(|id| id.as_i64())
        .ok_or_else(|| McpError::internal_error("Could not find collateral type ID in existing record. Update aborted to prevent data corruption.".to_string(), None))?;

    let mut payload = json!({
        "collateralTypeId": ctype_id,
        "locale": "en"
    });
    if let Some(v) = req.value { payload["value"] = json!(v); }
    if let Some(d) = req.description { payload["description"] = json!(d); }
    
    let res = adapter.execute_put(&format!("loans/{}/collaterals/{}", req.loan_id, req.collateral_id), &payload).await.map_err(to_err)?;
    to_result(res)
}

pub async fn delete_loan_collateral(adapter: &FineractAdapter, req: LoanCollateralIdReq) -> Result<CallToolResult, McpError> {
    let res = adapter.execute_delete(&format!("loans/{}/collaterals/{}", req.loan_id, req.collateral_id)).await.map_err(to_err)?;
    to_result(res)
}


pub async fn list_client_collaterals(adapter: &FineractAdapter, req: ClientIdReq) -> Result<CallToolResult, McpError> {
    let res = adapter.execute_get(&format!("clients/{}/collaterals", req.client_id), None).await.map_err(to_err)?;
    to_result(res)
}

pub async fn get_client_collateral(adapter: &FineractAdapter, req: ClientCollateralIdReq) -> Result<CallToolResult, McpError> {
    let res = adapter.execute_get(&format!("clients/{}/collaterals/{}", req.client_id, req.collateral_id), None).await.map_err(to_err)?;
    to_result(res)
}

pub async fn create_client_collateral(adapter: &FineractAdapter, req: CreateClientCollateralReq) -> Result<CallToolResult, McpError> {
    let ctype_id = match req.collateral_type_id {
        Some(id) => id,
        None => {
            // A failed lookup is reported, never read as "no types": that is how a
            // permission error used to end in a new global collateral type.
            let types = match adapter.execute_get("collateral-management", None).await {
                Ok(t) => t,
                Err(e) => return not_saved(format!(
                    "collateral_type_id is required, and the collateral types could not be loaded: {e}"
                )),
            };
            let Some(options) = collateral_type_options(Some(&types)) else {
                return not_saved(format!(
                    "collateral_type_id is required, and collateral-management did not return a list: {types}"
                ));
            };
            match choose_collateral_type(&options, req.description.as_deref(), "Admin > Products > Collateral Management") {
                Ok(id) => id,
                Err(message) => return not_saved(message),
            }
        }
    };
    let mut payload = json!({ "collateralId": ctype_id, "quantity": req.quantity.unwrap_or(1), "locale": "en" });
    if let Some(v) = req.value { payload["value"] = json!(v); }
    if let Some(d) = req.description { payload["description"] = json!(d); }
    
    let res = adapter.execute_post(&format!("clients/{}/collaterals", req.client_id), &payload).await.map_err(to_err)?;
    to_result(res)
}

pub async fn update_client_collateral(adapter: &FineractAdapter, req: UpdateClientCollateralReq) -> Result<CallToolResult, McpError> {
    let existing = adapter.execute_get(&format!("clients/{}/collaterals/{}", req.client_id, req.collateral_id), None).await.map_err(to_err)?;
    let collateral_id = existing.get("collateralId")
        .or_else(|| existing.get("collateral").and_then(|c| c.get("id")))
        .and_then(|id| id.as_i64())
        .ok_or_else(|| McpError::internal_error("Could not find collateral ID in existing record. Update aborted to prevent data corruption.".to_string(), None))?;
    let existing_qty = existing.get("quantity").and_then(|q| q.as_i64()).unwrap_or(1);

    let mut payload = json!({
        "collateralId": collateral_id,
        "quantity": req.quantity.unwrap_or(existing_qty),
        "locale": "en"
    });
    if let Some(v) = req.value { payload["value"] = json!(v); }
    if let Some(d) = req.description { payload["description"] = json!(d); }
    
    let res = adapter.execute_put(&format!("clients/{}/collaterals/{}", req.client_id, req.collateral_id), &payload).await.map_err(to_err)?;
    to_result(res)
}

pub async fn delete_client_collateral(adapter: &FineractAdapter, req: ClientCollateralIdReq) -> Result<CallToolResult, McpError> {
    let res = adapter.execute_delete(&format!("clients/{}/collaterals/{}", req.client_id, req.collateral_id)).await.map_err(to_err)?;
    to_result(res)
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::{
        body::Bytes,
        http::{Method, StatusCode, Uri},
        Json, Router,
    };
    use serde_json::Value;
    use std::sync::{Arc, Mutex};

    /// One request the stub received: method, path with query, JSON body.
    type Recorded = (String, String, Value);

    /// A local stand-in for Fineract. A `GET` to a path listed in `answers` gets that
    /// status and body; every other request gets `{"resourceId": 1}`. Every request is
    /// recorded so a test can check what the tool wrote, or that it wrote nothing.
    struct Stub {
        adapter: FineractAdapter,
        requests: Arc<Mutex<Vec<Recorded>>>,
    }

    impl Stub {
        async fn start(answers: Vec<(&'static str, u16, Value)>) -> Self {
            let requests: Arc<Mutex<Vec<Recorded>>> = Arc::default();
            let log = requests.clone();
            let answers = Arc::new(answers);
            let app = Router::new().fallback(move |method: Method, uri: Uri, body: Bytes| {
                let log = log.clone();
                let answers = answers.clone();
                async move {
                    let path = uri.path_and_query().map(|p| p.to_string()).unwrap_or_default();
                    let body = serde_json::from_slice(&body).unwrap_or(Value::Null);
                    log.lock().unwrap().push((method.to_string(), path, body));
                    if method == Method::GET {
                        if let Some((_, status, answer)) = answers.iter().find(|(p, _, _)| *p == uri.path()) {
                            return (StatusCode::from_u16(*status).unwrap(), Json(answer.clone()));
                        }
                    }
                    (StatusCode::OK, Json(json!({"resourceId": 1})))
                }
            });
            let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
            let addr = listener.local_addr().unwrap();
            tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
            Stub { adapter: FineractAdapter::with_base_url(&format!("http://{addr}")), requests }
        }

        fn requests(&self) -> Vec<Recorded> {
            self.requests.lock().unwrap().clone()
        }

        /// `(path, body)` of every request other than GET: what the tool wrote to Fineract.
        fn writes(&self) -> Vec<(String, Value)> {
            self.requests().into_iter().filter(|(m, _, _)| m != "GET").map(|(_, p, b)| (p, b)).collect()
        }
    }

    fn result_text(result: &CallToolResult) -> (String, bool) {
        let value = serde_json::to_value(result).unwrap();
        let text = value["content"][0]["text"].as_str().unwrap_or_default().to_string();
        (text, value["isError"].as_bool().unwrap_or(false))
    }

    fn loan_req(collateral_type_id: Option<i64>, description: Option<&str>) -> CreateLoanCollateralReq {
        CreateLoanCollateralReq { loan_id: 7, collateral_type_id, value: Some(25000.0), description: description.map(String::from) }
    }

    fn client_req(collateral_type_id: Option<i64>, description: Option<&str>) -> CreateClientCollateralReq {
        CreateClientCollateralReq { client_id: 1, collateral_type_id, value: Some(25000.0), quantity: None, description: description.map(String::from) }
    }

    fn loan_template(types: Value) -> Vec<(&'static str, u16, Value)> {
        vec![("/loans/7/collaterals/template", 200, json!({"allowedCollateralTypes": types}))]
    }

    const HINT: &str = "Admin > Products > Collateral Management";

    // choose_collateral_type

    #[test]
    fn no_configured_types_is_an_error_that_says_where_to_add_one() {
        let err = choose_collateral_type(&[], Some("gold"), HINT).unwrap_err();
        assert!(err.contains("no collateral types are configured"), "{err}");
        assert!(err.contains(HINT), "{err}");
    }

    #[test]
    fn the_only_type_is_used_when_the_description_names_it() {
        let options = [(5, "House".to_string())];
        assert_eq!(choose_collateral_type(&options, Some("3-bedroom house on Main St"), HINT), Ok(5));
    }

    #[test]
    fn the_only_type_is_not_used_without_a_description() {
        let options = [(5, "House".to_string())];
        for description in [None, Some(""), Some("   ")] {
            let err = choose_collateral_type(&options, description, HINT).unwrap_err();
            assert!(err.contains("House (ID: 5)"), "{err}");
            assert!(err.contains("no description was given"), "{err}");
        }
    }

    #[test]
    fn the_only_type_is_not_used_when_the_description_is_something_else() {
        let options = [(5, "Vehicle".to_string())];
        let err = choose_collateral_type(&options, Some("gold jewellery"), HINT).unwrap_err();
        assert!(err.contains("Vehicle (ID: 5)"), "{err}");
        assert!(err.contains("Ask the user"), "{err}");
    }

    #[test]
    fn several_types_are_listed_for_the_user_to_choose() {
        let options = [(3, "Gold".to_string()), (5, "Vehicle".to_string())];
        let err = choose_collateral_type(&options, Some("gold ring"), HINT).unwrap_err();
        assert!(err.contains("Gold (ID: 3), Vehicle (ID: 5)"), "{err}");
    }

    #[test]
    fn a_blank_type_name_never_matches_a_description() {
        let options = [(9, "  ".to_string())];
        assert!(choose_collateral_type(&options, Some("anything"), HINT).is_err());
    }

    #[test]
    fn a_type_name_inside_another_word_does_not_match() {
        let options = [(4, "Car".to_string())];
        let err = choose_collateral_type(&options, Some("18-carat gold necklace"), HINT).unwrap_err();
        assert!(err.contains("Car (ID: 4)"), "{err}");
        assert_eq!(choose_collateral_type(&options, Some("Red CAR, 2019"), HINT), Ok(4));
    }

    #[test]
    fn a_multi_word_type_name_matches_as_a_phrase() {
        let options = [(6, "Gold Jewellery".to_string())];
        assert_eq!(choose_collateral_type(&options, Some("22k gold  jewellery set"), HINT), Ok(6));
        assert!(choose_collateral_type(&options, Some("gold coins and jewellery"), HINT).is_err());
    }

    #[test]
    fn options_skip_entries_without_a_numeric_id_and_reject_non_lists() {
        let types = json!([{"id": 3, "name": "Gold"}, {"name": "No id"}, {"id": "x", "name": "Bad id"}]);
        assert_eq!(collateral_type_options(Some(&types)), Some(vec![(3, "Gold".to_string())]));
        assert_eq!(collateral_type_options(Some(&json!({"error": "not a list"}))), None);
        assert_eq!(collateral_type_options(None), None);
    }

    // create_client_collateral

    #[tokio::test]
    async fn client_lookup_error_is_returned_and_nothing_is_written() {
        let stub = Stub::start(vec![("/collateral-management", 403, json!({"developerMessage": "User has no authority"}))]).await;
        let result = create_client_collateral(&stub.adapter, client_req(None, Some("gold jewellery"))).await.unwrap();

        let (text, is_error) = result_text(&result);
        assert!(is_error);
        assert!(text.contains("could not be loaded"), "{text}");
        assert!(text.contains("User has no authority"), "{text}");
        assert!(stub.writes().is_empty(), "{:?}", stub.writes());
    }

    #[tokio::test]
    async fn client_with_no_types_configured_creates_no_global_type() {
        let stub = Stub::start(vec![("/collateral-management", 200, json!([]))]).await;
        let result = create_client_collateral(&stub.adapter, client_req(None, Some("gold jewellery"))).await.unwrap();

        let (text, is_error) = result_text(&result);
        assert!(is_error);
        assert!(text.contains("no collateral types are configured"), "{text}");
        assert!(stub.writes().is_empty(), "{:?}", stub.writes());
    }

    #[tokio::test]
    async fn client_with_one_unrelated_type_saves_nothing_and_lists_it() {
        let stub = Stub::start(vec![("/collateral-management", 200, json!([{"id": 5, "name": "Vehicle"}]))]).await;
        let result = create_client_collateral(&stub.adapter, client_req(None, Some("gold jewellery"))).await.unwrap();

        let (text, is_error) = result_text(&result);
        assert!(is_error);
        assert!(text.contains("Vehicle (ID: 5)"), "{text}");
        assert!(stub.writes().is_empty(), "{:?}", stub.writes());
    }

    #[tokio::test]
    async fn client_with_one_type_and_no_description_saves_nothing() {
        let stub = Stub::start(vec![("/collateral-management", 200, json!([{"id": 5, "name": "Gold"}]))]).await;
        let result = create_client_collateral(&stub.adapter, client_req(None, None)).await.unwrap();

        let (text, is_error) = result_text(&result);
        assert!(is_error);
        assert!(text.contains("Gold (ID: 5)"), "{text}");
        assert!(stub.writes().is_empty(), "{:?}", stub.writes());
    }

    #[tokio::test]
    async fn client_with_one_matching_type_uses_it() {
        let stub = Stub::start(vec![("/collateral-management", 200, json!([{"id": 5, "name": "Gold"}]))]).await;
        create_client_collateral(&stub.adapter, client_req(None, Some("gold jewellery"))).await.unwrap();

        let writes = stub.writes();
        assert_eq!(writes.len(), 1, "{writes:?}");
        assert_eq!(writes[0].0, "/clients/1/collaterals");
        assert_eq!(writes[0].1["collateralId"], 5);
    }

    #[tokio::test]
    async fn client_type_id_given_is_the_one_sent_without_any_lookup() {
        let stub = Stub::start(vec![]).await;
        create_client_collateral(&stub.adapter, client_req(Some(12), Some("gold jewellery"))).await.unwrap();

        let requests = stub.requests();
        assert_eq!(requests.len(), 1, "{requests:?}");
        assert_eq!(requests[0].1, "/clients/1/collaterals");
        assert_eq!(requests[0].2["collateralId"], 12);
    }

    // create_loan_collateral

    #[tokio::test]
    async fn loan_with_no_allowed_types_adds_no_code_value() {
        let stub = Stub::start(loan_template(json!([]))).await;
        let result = create_loan_collateral(&stub.adapter, loan_req(None, Some("Gold chian"))).await.unwrap();

        let (text, is_error) = result_text(&result);
        assert!(is_error);
        assert!(text.contains("LoanCollateral"), "{text}");
        assert!(stub.writes().is_empty(), "{:?}", stub.writes());
    }

    #[tokio::test]
    async fn loan_template_error_is_returned_and_nothing_is_written() {
        let stub = Stub::start(vec![("/loans/7/collaterals/template", 500, json!({"developerMessage": "database unavailable"}))]).await;
        let result = create_loan_collateral(&stub.adapter, loan_req(None, None)).await.unwrap();

        let (text, is_error) = result_text(&result);
        assert!(is_error);
        assert!(text.contains("could not be loaded"), "{text}");
        assert!(stub.writes().is_empty(), "{:?}", stub.writes());
    }

    #[tokio::test]
    async fn loan_with_one_unrelated_type_saves_nothing() {
        let stub = Stub::start(loan_template(json!([{"id": 21, "name": "Vehicle"}]))).await;
        let result = create_loan_collateral(&stub.adapter, loan_req(None, Some("gold jewellery"))).await.unwrap();

        let (text, is_error) = result_text(&result);
        assert!(is_error);
        assert!(text.contains("Vehicle (ID: 21)"), "{text}");
        assert!(stub.writes().is_empty(), "{:?}", stub.writes());
    }

    #[tokio::test]
    async fn loan_with_several_types_lists_them() {
        let stub = Stub::start(loan_template(json!([{"id": 21, "name": "Vehicle"}, {"id": 22, "name": "Gold"}]))).await;
        let result = create_loan_collateral(&stub.adapter, loan_req(None, Some("gold jewellery"))).await.unwrap();

        let (text, is_error) = result_text(&result);
        assert!(is_error);
        assert!(text.contains("Vehicle (ID: 21), Gold (ID: 22)"), "{text}");
        assert!(stub.writes().is_empty(), "{:?}", stub.writes());
    }

    #[tokio::test]
    async fn loan_type_id_given_is_the_one_sent() {
        let stub = Stub::start(vec![]).await;
        create_loan_collateral(&stub.adapter, loan_req(Some(22), Some("gold jewellery"))).await.unwrap();

        let writes = stub.writes();
        assert_eq!(writes.len(), 1, "{writes:?}");
        assert_eq!(writes[0].0, "/loans/7/collaterals");
        assert_eq!(writes[0].1["collateralTypeId"], 22);
        assert_eq!(writes[0].1["value"], 25000.0);
    }
}
