package com.wpsdk.global.core;

/** Compile-time stub of the WPSDK callback contract (Global 252). */
public interface IGlobalSdkAPICallback {
    interface IInitCallback {
        void finish();
    }

    interface ILoginCallback {
        void onDisagreePrivacy();
        void onLoginCancel();
        void onLoginFail(int code, String message, String detail);
        void onLoginSuccess(String userId, String token, String loginMethod);
    }

    interface ILogoutCallback {
        void onLogoutFail(int code, String message);
        void onLogoutSuccess(String value);
    }
}
