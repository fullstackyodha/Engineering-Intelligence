import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { bootstrapApplication } from '@angular/platform-browser';
import { provideRouter } from '@angular/router';
import { AppComponent } from './app/app.component';
import { APP_ROUTES } from './app/app.routes';
import { apiErrorInterceptor } from './app/core/interceptors/api-error.interceptor';
import { sessionHeadersInterceptor } from './app/core/interceptors/session-headers.interceptor';

bootstrapApplication(AppComponent, {
  providers: [
    provideRouter(APP_ROUTES),
    provideHttpClient(withInterceptors([sessionHeadersInterceptor, apiErrorInterceptor])),
  ],
}).catch((err) => console.error(err));
