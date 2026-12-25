use std::fmt::Write;
use time::{Date, Month};

pub fn is_http_url(value: &str) -> bool {
    // URL parsers can repair a missing authority (e.g. https:///path).
    let Some((scheme, rest)) = value.split_once("://") else {
        return false;
    };
    (scheme.eq_ignore_ascii_case("http") || scheme.eq_ignore_ascii_case("https"))
        && !rest.starts_with(['/', '\\'])
        && !value.chars().any(char::is_whitespace)
        && reqwest::Url::parse(value).is_ok_and(|url| url.has_host())
}

pub fn site_url(value: &str) -> Result<(), String> {
    let valid = if let Some(domain) = value.strip_prefix("sc-domain:") {
        domain.split('.').all(|label| {
            !label.is_empty()
                && !label.starts_with('-')
                && !label.ends_with('-')
                && label.chars().all(|c| c == '-' || c.is_alphanumeric())
        })
    } else {
        is_http_url(value)
    };
    if !valid {
        return Err(format!(
            "Invalid siteUrl '{value}': expected a domain property (sc-domain:example.com) or a URL-prefix property (https://www.example.com/)."
        ));
    }
    Ok(())
}

pub fn encode_segment(value: &str) -> String {
    let mut encoded = String::new();
    for b in value.bytes() {
        if b.is_ascii_alphanumeric() || b"-._~".contains(&b) {
            encoded.push(b as char);
        } else {
            write!(encoded, "%{b:02X}").unwrap();
        }
    }
    encoded
}

pub fn dates(start: &str, end: &str) -> Result<(), String> {
    for (name, s) in [("start_date", start), ("end_date", end)] {
        if s.len() != 10
            || !s.bytes().enumerate().all(|(i, b)| {
                if matches!(i, 4 | 7) {
                    b == b'-'
                } else {
                    b.is_ascii_digit()
                }
            })
        {
            return Err(format!(
                "Invalid {name} '{s}': expected YYYY-MM-DD (e.g. 2026-12-01)."
            ));
        }
        let year = s[..4].parse().unwrap();
        let month = Month::try_from(s[5..7].parse::<u8>().unwrap());
        let day = s[8..].parse().unwrap();
        if year == 0
            || month
                .and_then(|m| Date::from_calendar_date(year, m, day))
                .is_err()
        {
            return Err(format!(
                "Invalid {name} '{s}': expected a real calendar date."
            ));
        }
    }
    if start > end {
        return Err(format!("start_date {start} is after end_date {end}."));
    }
    Ok(())
}

pub fn timeout(seconds: f64) -> Result<(), String> {
    if !seconds.is_finite() || seconds < 0.0 {
        return Err("timeout_s must be finite and nonnegative".into());
    }
    Ok(())
}
