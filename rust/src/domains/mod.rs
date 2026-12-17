// Copyright since 2025 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.

pub mod accounting;
pub mod clients;
pub mod groups;
pub mod loans;
pub mod savings;
pub mod staff;
pub mod bulk;
pub mod charges;
pub mod collaterals;

/// The answer when a tool needs an id and the caller gave none. These ids are different in every
/// tenant, so the tool does nothing and lists what there is to choose from.
pub(crate) fn ask_for<'a>(arg: &str, what: &str, options: impl Iterator<Item = &'a serde_json::Value>) -> rmcp::ErrorData {
    let options: Vec<String> = options.map(|o| format!("{} (ID: {})", o["name"].as_str().unwrap_or("Unknown"), o["id"])).collect();
    let next = if options.is_empty() { format!("Fineract has no {what} to choose from") } else { format!("Ask the user which {what} to use: {}", options.join(", ")) };
    rmcp::ErrorData::invalid_params(format!("{arg} is required, nothing was changed. {next}"), None)
}
