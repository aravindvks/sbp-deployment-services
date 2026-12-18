package com.sutherland.sbp.ds.controlplane;

import org.springframework.http.HttpStatus;

/** A refusal or failure the API reports as problem+json with this status. */
public class ApiException extends RuntimeException {

    private final HttpStatus status;

    public ApiException(HttpStatus status, String detail) {
        super(detail);
        this.status = status;
    }

    public HttpStatus status() {
        return status;
    }
}
