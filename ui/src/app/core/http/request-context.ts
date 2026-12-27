import { HttpContextToken } from '@angular/common/http';

/** Marks a request to an external (presigned) URL that must not receive console auth headers. */
export const EXTERNAL_REQUEST = new HttpContextToken<boolean>(() => false);
